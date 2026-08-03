import asyncio
import json
from fastapi import FastAPI, UploadFile, File, Form, Depends, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from starlette.websockets import WebSocketState
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional
from sqlalchemy.orm import Session
import fitz
import os
import uuid
import hashlib

# ✅ Deepgram — realtime STT + streaming TTS
# NOTE: this code targets the deepgram-sdk 3.x API surface (asynclive / asyncwebsocket,
# LiveTranscriptionEvents). The SDK has broken its API across major versions
# (v3 -> v4 -> v7), so before running: `pip show deepgram-sdk` and, if you're not on a
# 3.x release, either `pip install "deepgram-sdk==3.11.0"` or adapt the event/method
# names below to match your installed version's docs.
from deepgram import (
    DeepgramClient,
    DeepgramClientOptions,
    LiveTranscriptionEvents,
    # SpeakWebSocketEvents,
    LiveOptions,
    # SpeakWSOptions,
)

from Agent.agent import chat_stream
from db import SessionLocal
from crud.session import create_session, get_sessions
from crud.message import create_message, get_messages
from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.document_loaders import (
     TextLoader, Docx2txtLoader
)

from qdrant_client import QdrantClient
from langchain_qdrant import QdrantVectorStore
from qdrant_client.models import VectorParams, Distance, Filter, FieldCondition, MatchValue
GAP_THRESHOLD_PT = 1.5

# ===========================
# DB Dependency
# ===========================
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


app = FastAPI()

# ===========================
# MCP Router
# ===========================
from mcp_client.router import mcp_router
app.include_router(mcp_router)

# 🔊 serve audio files (kept for any static playback needs elsewhere)
os.makedirs("audio", exist_ok=True)
app.mount("/audio", StaticFiles(directory="audio"), name="audio")


# ===========================
# CORS
# ===========================
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ===========================
# Request schema
# ===========================
class ChatRequest(BaseModel):
    message: str
    session_id: str
    file_id: Optional[str] = None
    thread_id: str = "default"

# ===========================
# Qdrant Setup
# ===========================
qdrant_client = QdrantClient(url="http://localhost:6333")

@app.on_event("startup")
def startup():
    try:
        qdrant_client.get_collection("docs")
    except:
        qdrant_client.create_collection(
            collection_name="docs",
            vectors_config=VectorParams(
                size=1536,
                distance=Distance.COSINE,
            ),
        )

def calculate_file_hash(file_path: str) -> str:
    """
    Calculate SHA-256 hash of a file.
    Used to detect duplicate uploads.
    """
    sha256 = hashlib.sha256()

    with open(file_path, "rb") as f:
        while chunk := f.read(8192):
            sha256.update(chunk)

    return sha256.hexdigest()

@app.get("/")
def home():
    return {
        "message": "Backend is running!",
        "docs": "/docs"
    }
# ===========================
# Upload API
# ===========================
def _reconstruct_line(spans: list[tuple[float, float, str]]) -> str:
    """
    spans: list of (x0, x1, text) for one visual line, sorted by x0.
    Inserts a space wherever the horizontal gap between spans exceeds
    GAP_THRESHOLD_PT — purely based on geometry, no word lists, no
    domain knowledge. Works identically for names, URLs, code, numbers,
    or anything else.
    """
    if not spans:
        return ""
    out = spans[0][2]
    prev_x1 = spans[0][1]
    for x0, x1, text in spans[1:]:
        gap = x0 - prev_x1
        if gap > GAP_THRESHOLD_PT and not out.endswith(" ") and not text.startswith(" "):
            out += " "
        out += text
        prev_x1 = x1
    return out
 
 
def extract_pdf_text_layout_aware(file_path: str) -> list[Document]:
    """
    Extract text from a PDF using span-level layout data so visually
    separate text (different columns, icon-prefixed rows, adjacent
    links with no embedded space) gets a space between it, even when
    the PDF itself never included a space character there. Returns one
    LangChain Document per page.
    """
    docs = []
    pdf = fitz.open(file_path)
 
    for page_num, page in enumerate(pdf):
        raw = page.get_text("dict")
        lines_text = []
 
        for block in raw.get("blocks", []):
            for line in block.get("lines", []):
                spans = []
                for span in line.get("spans", []):
                    text = span.get("text", "")
                    if not text:
                        continue
                    x0, y0, x1, y1 = span["bbox"]
                    spans.append((x0, x1, text))
                spans.sort(key=lambda s: s[0])  # left to right
                if spans:
                    lines_text.append(_reconstruct_line(spans))
 
        page_text = "\n".join(lines_text)
        docs.append(
            Document(
                page_content=page_text,
                metadata={"source": file_path, "page": page_num},
            )
        )
 
    pdf.close()
    return docs
 
 
def load_document(file_location: str, ext: str):
    """Load a document with the best available extraction for its type."""
    if ext == ".pdf":
        return extract_pdf_text_layout_aware(file_location)
    elif ext == ".txt":
        return TextLoader(file_location).load()
    elif ext == ".docx":
        return Docx2txtLoader(file_location).load()
    else:
        return None
 
 
@app.post("/upload")
async def upload(file: UploadFile = File(...), session_id: str = Form(...)):
    ext = os.path.splitext(file.filename)[1].lower()

    file_id = str(uuid.uuid4())
    file_location = f"temp_{file_id}{ext}"

    # Save uploaded file
    with open(file_location, "wb") as f:
        f.write(await file.read())

    # ----------------------------------------------------
    # Calculate SHA-256 hash
    # ----------------------------------------------------
    file_hash = calculate_file_hash(file_location)

    # ----------------------------------------------------
    # Check whether this file already exists
    # ----------------------------------------------------
    existing, _ = qdrant_client.scroll(
        collection_name="docs",
        scroll_filter=Filter(
            must=[
                FieldCondition(
                    key="metadata.file_hash",
                    match=MatchValue(value=file_hash),
                )
            ]
        ),
        limit=1,
        with_payload=True,
    )

    if existing:
        existing_file_id = existing[0].payload["metadata"]["file_id"]

        os.remove(file_location)

        return {
            "message": "This file has already been uploaded.",
            "file_id": existing_file_id,
            "duplicate": True,
        }

    # ----------------------------------------------------
    # Load document
    # ----------------------------------------------------
    docs = load_document(file_location, ext)

    if docs is None:
        os.remove(file_location)
        return {"error": "Unsupported file"}

    # ----------------------------------------------------
    # Split document
    # ----------------------------------------------------
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=100,
    )

    chunks = splitter.split_documents(docs)

    # ----------------------------------------------------
    # Add metadata
    # ----------------------------------------------------
    for chunk in chunks:
        chunk.metadata["file_id"] = file_id
        chunk.metadata["session_id"] = session_id
        chunk.metadata["file_hash"] = file_hash

    # ----------------------------------------------------
    # Embeddings
    # ----------------------------------------------------
    embeddings = OpenAIEmbeddings(
        model="text-embedding-3-small"
    )

    vectorstore = QdrantVectorStore(
        client=qdrant_client,
        collection_name="docs",
        embedding=embeddings,
    )

    vectorstore.add_documents(chunks)

    os.remove(file_location)

    return {
        "file_id": file_id,
        "duplicate": False,
    }

# ===========================
# Sessions API
# ===========================
@app.get("/sessions")
def sessions(db: Session = Depends(get_db)):
    return get_sessions(db, "demo_user")


@app.get("/messages/{session_id}")
def messages(session_id: str, db: Session = Depends(get_db)):
    msgs = get_messages(db, session_id)
    return [{"role": m.role, "content": m.content} for m in msgs]


# ===========================
# 🎙️ REALTIME VOICE PIPELINE
#
#   Browser (WebRTC mic) --WS(binary linear16 PCM)--> FastAPI
#     -> Deepgram Live STT (streaming)
#     -> LangGraph agent (chat_stream) — memory / RAG / tools live inside it
#     -> Deepgram streaming TTS
#     -> FastAPI --WS(binary linear16 PCM)--> Browser audio player
#
# The browser must send raw 16-bit PCM, mono, 16kHz frames as binary WS
# messages (use an AudioWorklet to downsample/convert from the mic —
# raw webm/opus blobs won't work here since Deepgram's live socket
# expects a continuous raw/encoded stream you declare up front, not
# self-contained container files per chunk).
# ===========================

DEEPGRAM_API_KEY = os.getenv("DEEPGRAM_API_KEY")
_dg_config = DeepgramClientOptions(options={"keepalive": "true"})
deepgram = DeepgramClient(DEEPGRAM_API_KEY, _dg_config)

async def safe_send_json(ws, data):
    try:
        if ws.client_state == WebSocketState.CONNECTED:
            await ws.send_json(data)
    except Exception:
        pass


async def safe_send_bytes(ws, data):
    try:
        if ws.client_state == WebSocketState.CONNECTED:
            await ws.send_bytes(data)
    except Exception:
        pass
@app.websocket("/ws/voice")
async def voice_ws(websocket: WebSocket):
    await websocket.accept()

    session_id = websocket.query_params.get("session_id") or str(uuid.uuid4())
    thread_id = websocket.query_params.get("thread_id", "default")
    file_id = websocket.query_params.get("file_id")
    user_id = "demo_user"

    setup_db = SessionLocal()
    try:
        create_session(setup_db, session_id, user_id)
    except Exception as e:
        print("DB pre-save error:", e)
    finally:
        setup_db.close()

    # tts_audio_queue: asyncio.Queue = asyncio.Queue()
    turn_in_progress = False  # prevents overlapping agent turns from one speaker

    # -----------------------------------------------------
    # 1. Deepgram Live STT connection (one per browser connection)
    # -----------------------------------------------------
    dg_connection = deepgram.listen.asynclive.v("1")

    async def on_transcript(self, result, **kwargs):
        nonlocal turn_in_progress
        try:
            alt = result.channel.alternatives[0]
            transcript = alt.transcript
            if not transcript:
                return
            # Only act on a finalized end-of-utterance, and don't stack turns
            if result.is_final and getattr(result, "speech_final", True) and not turn_in_progress:
                turn_in_progress = True
                asyncio.create_task(handle_user_utterance(transcript))
        except Exception as e:
            print("STT transcript parse error:", e)

    async def on_stt_error(self, error, **kwargs):
        print("Deepgram STT error:", error)

    dg_connection.on(LiveTranscriptionEvents.Transcript, on_transcript)
    dg_connection.on(LiveTranscriptionEvents.Error, on_stt_error)

    stt_options = LiveOptions(
        model="nova-2",
        language="en-US",
        encoding="linear16",
        sample_rate=16000,
        channels=1,
        interim_results=True,
        smart_format=True,
        endpointing=300,
        vad_events=True,
    )

    stt_started = await dg_connection.start(stt_options)
    if not stt_started:
        await websocket.close(code=1011, reason="Could not start Deepgram STT")
        return

    # # -----------------------------------------------------
    # # 2. Deepgram streaming TTS connection
    # # -----------------------------------------------------
    # speak_connection = deepgram.speak.asyncwebsocket.v("1")

    # async def on_tts_audio(self, data, **kwargs):
    #     await tts_audio_queue.put(data)

    # async def on_tts_flushed(self, **kwargs):
    #     # Marks "this sentence's audio is fully sent" for the writer task
    #     await tts_audio_queue.put(None)

    # async def on_tts_error(self, error, **kwargs):
    #     print("Deepgram TTS error:", error)

    # speak_connection.on(SpeakWebSocketEvents.AudioData, on_tts_audio)
    # speak_connection.on(SpeakWebSocketEvents.Flushed, on_tts_flushed)
    # speak_connection.on(SpeakWebSocketEvents.Error, on_tts_error)

    # tts_options = SpeakWSOptions(
    #     model="aura-asteria-en",
    #     encoding="linear16",
    #     sample_rate=16000,
    # )
    # await speak_connection.start(tts_options)

    # -----------------------------------------------------
    # 3. Writer task — forwards finished TTS audio to the browser
    # -----------------------------------------------------
    # async def audio_writer():
    #     while True:
    #         chunk = await tts_audio_queue.get()

    #         if websocket.client_state != WebSocketState.CONNECTED:
    #             break

    #         try:
    #             if chunk is None:
    #                 await safe_send_json(websocket, {"type": "tts_chunk_end"})
    #             else:
    #                 await safe_send_bytes(websocket, chunk)
    #         except Exception:
    #             break

    # writer_task = asyncio.create_task(audio_writer())

    # -----------------------------------------------------
    # 4. One full turn: transcript -> LangGraph agent -> streaming TTS
    # -----------------------------------------------------
    async def handle_user_utterance(transcript: str):
        nonlocal turn_in_progress
        turn_db = SessionLocal()
        try:
            if websocket.client_state == WebSocketState.CONNECTED:
                await safe_send_json(websocket, {
                    "type": "user_transcript",
                    "text": transcript
                })

            try:
                create_message(turn_db, session_id, user_id, "user", transcript)
            except Exception as e:
                print("DB user-msg save error:", e)

            full_reply = ""
            sentence_buffer = ""

            # chat_stream must be a sync generator yielding text tokens —
            # run it in a thread so it doesn't block the event loop.
            def _run_agent():
                for tok in chat_stream(transcript, session_id, file_id):
                    yield tok

            loop = asyncio.get_event_loop()
            gen = _run_agent()

            def _next_token():
                try:
                    return next(gen)
                except StopIteration:
                    return None

            while True:
                token = await loop.run_in_executor(None, _next_token)
                if token is None:
                    break

                full_reply += token
                sentence_buffer += token
                
                if websocket.client_state == WebSocketState.CONNECTED:
                    await safe_send_json(websocket, {"type": "llm_token", "text": token})

            #     # Flush to TTS at sentence boundaries so audio starts
            #     # before the whole reply has finished generating.
            #     if sentence_buffer.rstrip().endswith((".", "!", "?", "\n")):
            #         text_to_speak = sentence_buffer.strip()
            #         if text_to_speak:
            #             await safe_send_json(speak_connection, text_to_speak)
            #             await safe_send_bytes(speak_connection, b"")
            #         sentence_buffer = ""

            # if sentence_buffer.strip():
            #     await safe_send_json(speak_connection, sentence_buffer.strip())
            #     await safe_send_bytes(speak_connection, b"")

            try:
                create_message(turn_db, session_id, user_id, "ai", full_reply)
            except Exception as e:
                print("DB ai-msg save error:", e)

            if websocket.client_state == WebSocketState.CONNECTED:
                await safe_send_json(websocket, {"type": "agent_done", "text": full_reply})

        except Exception as e:
            print("Voice turn error:", e)
            try:
                await safe_send_json(websocket, {"type": "error", "message": str(e)})
            except Exception:
                pass
        finally:
            turn_db.close()
            turn_in_progress = False

    # -----------------------------------------------------
    # 5. Receive loop — raw mic audio in, forwarded to Deepgram STT
    # -----------------------------------------------------
    try:
        while True:
            message = await websocket.receive()

            if message.get("type") == "websocket.disconnect":
                break

    # Audio chunks
            if message.get("bytes") is not None:
              await dg_connection.send(message["bytes"])
              continue

    # Control messages
            if message.get("text") is not None:
              try:
                 control = json.loads(message["text"])
              except json.JSONDecodeError:
               continue

            if control.get("type") == "end_of_audio":
               print("User stopped speaking")
            continue

            if control.get("type") == "close":
                break
    except WebSocketDisconnect:
        pass
    finally:
        # writer_task.cancel()

        # try:
        #  await writer_task
        # except asyncio.CancelledError:
        #  pass
        try:
            await dg_connection.finish()
        except Exception:
            pass
        # try:
        #     await speak_connection.finish()
        # except Exception:
            # pass


@app.post("/chat/stream")
async def chat_stream_api(req: ChatRequest):
    user_id = "demo_user"

    def event_generator():
        # Own DB session — must not rely on Depends(get_db) here,
        # since that closes before the generator finishes streaming.
        db = SessionLocal()
        try:
            create_session(db, req.session_id, user_id)
            create_message(db, req.session_id, user_id, "user", req.message)
        except Exception as e:
            print("DB pre-save error:", e)

        full_reply = ""
        try:
            for piece in chat_stream(req.message, req.session_id, req.file_id):
                full_reply += piece
                yield piece
        finally:
            try:
                create_message(db, req.session_id, user_id, "ai", full_reply)
            except Exception as e:
                print("DB post-save error:", e)
            db.close()

    return StreamingResponse(event_generator(), media_type="text/plain")