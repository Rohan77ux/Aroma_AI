import asyncio
import json
import logging
from fastapi import FastAPI, UploadFile, File, Form, Depends, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from starlette.websockets import WebSocketState
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional, List
from sqlalchemy.orm import Session
import os
import uuid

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
from qdrant_client import QdrantClient
from qdrant_client.models import VectorParams, Distance

# RAG services & RabbitMQ producer
from rag_services import calculate_file_hash, calculate_bytes_hash, check_duplicate
from minio_client import upload_file as minio_upload, ensure_bucket
from rag_rabbitmq.producer import publish_pdf_job, close as close_rabbitmq
from crud.document import (
    create_document,
    update_document_status,
    get_document,
    get_documents_by_session,
)
from models.document import DocumentStatus
import jwt
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException, Security, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from crud.user import create_user, get_user_by_email, verify_password

logger = logging.getLogger(__name__)

JWT_SECRET = os.getenv("JWT_SECRET", "aroma-deepmind-super-secret-key-2026")
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 1 week

security = HTTPBearer()

def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM)

def get_current_user_id(credentials: HTTPAuthorizationCredentials = Security(security)) -> str:
    token = credentials.credentials
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token",
            )
        return user_id
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
        )

class AuthRequest(BaseModel):
    email: str
    password: str

# Local uploads dir kept as fallback for legacy files
UPLOADS_DIR = "uploads"
os.makedirs(UPLOADS_DIR, exist_ok=True)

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
    # Ensure Qdrant collection exists
    try:
        qdrant_client.get_collection("docs")
    except Exception:
        qdrant_client.create_collection(
            collection_name="docs",
            vectors_config=VectorParams(
                size=1536,
                distance=Distance.COSINE,
            ),
        )

    # Ensure MinIO bucket exists
    try:
        ensure_bucket()
        logger.info("MinIO bucket ready")
    except Exception as e:
        logger.warning("MinIO bucket init failed (non-fatal): %s", e)

@app.get("/")
def home():
    return {
        "message": "Backend is running!",
        "docs": "/docs"
    }


@app.post("/auth/signup")
def signup(req: AuthRequest, db: Session = Depends(get_db)):
    if get_user_by_email(db, req.email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )
    user = create_user(db, req.email, req.password)
    token = create_access_token({"sub": user.id, "email": user.email})
    return {"token": token, "email": user.email, "user_id": user.id}


@app.post("/auth/signin")
def signin(req: AuthRequest, db: Session = Depends(get_db)):
    user = get_user_by_email(db, req.email)
    if not user or not verify_password(req.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
    token = create_access_token({"sub": user.id, "email": user.email})
    return {"token": token, "email": user.email, "user_id": user.id}


# ===========================
# Upload API (async via RabbitMQ)
# ===========================
@app.post("/upload")
async def upload(
    files: List[UploadFile] = File(...),
    session_id: str = Form(...),
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """
    Upload one or more documents for RAG ingestion.

    Files are uploaded to MinIO (object storage), metadata is stored
    in the DB, and one RabbitMQ job is published per file. The actual
    PDF processing (extract → chunk → embed → Qdrant) happens
    asynchronously in the worker.
    """
    # Verify session ownership or create it
    from models.session import Session as DbSession
    existing_sess = db.query(DbSession).filter(DbSession.id == session_id).first()
    if existing_sess:
        if existing_sess.user_id != user_id:
            raise HTTPException(status_code=403, detail="Access denied to session")
    else:
        create_session(db, session_id, user_id)

    results = []

    for file in files:
        ext = os.path.splitext(file.filename)[1].lower()

        # Validate file type early
        if ext not in (".pdf", ".txt", ".docx"):
            results.append({
                "filename": file.filename,
                "error": f"Unsupported file type: {ext}",
            })
            continue

        file_id = str(uuid.uuid4())

        # Read file into memory
        file_data = await file.read()

        # Check for duplicates via file hash (in-memory, no disk)
        file_hash = calculate_bytes_hash(file_data)
        existing_file_id = check_duplicate(qdrant_client, file_hash, session_id)

        if existing_file_id:
            results.append({
                "filename": file.filename,
                "file_id": existing_file_id,
                "duplicate": True,
                "status": "ALREADY_EXISTS",
            })
            continue

        # Upload to MinIO
        try:
            object_key = minio_upload(file_id, ext, file_data)
        except Exception as e:
            logger.error("MinIO upload failed for %s: %s", file.filename, e)
            results.append({
                "filename": file.filename,
                "error": f"Storage upload failed: {e}",
            })
            continue

        # Create document record in DB (file_path stores MinIO object key)
        create_document(
            db=db,
            file_id=file_id,
            filename=file.filename,
            file_path=object_key,
            file_hash=file_hash,
            session_id=session_id,
        )

        # Publish RabbitMQ job
        try:
            await publish_pdf_job(
                file_id=file_id,
                object_key=object_key,
                filename=file.filename,
                session_id=session_id,
            )
            update_document_status(db, file_id, DocumentStatus.QUEUED)
            logger.info("Queued: file_id=%s, filename=%s", file_id, file.filename)
        except Exception as e:
            logger.error("Failed to queue %s: %s", file.filename, e)
            update_document_status(
                db, file_id, DocumentStatus.FAILED,
                error_message=f"Failed to queue: {e}",
            )

        results.append({
            "filename": file.filename,
            "file_id": file_id,
            "duplicate": False,
            "status": "QUEUED",
        })

    return {"files": results}


# ===========================
# Document Status API
# ===========================
@app.get("/upload/status/{file_id}")
def document_status(
    file_id: str,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """Get the processing status of a single document."""
    doc = get_document(db, file_id)
    if not doc:
        return {"error": "Document not found"}

    # Verify session ownership
    from models.session import Session as DbSession
    sess = db.query(DbSession).filter(DbSession.id == doc.session_id).first()
    if not sess or sess.user_id != user_id:
        raise HTTPException(status_code=403, detail="Access denied")

    return {
        "file_id": doc.id,
        "filename": doc.filename,
        "status": doc.status,
        "error_message": doc.error_message,
        "chunk_count": doc.chunk_count,
        "created_at": str(doc.created_at) if doc.created_at else None,
        "updated_at": str(doc.updated_at) if doc.updated_at else None,
    }


@app.get("/upload/status/session/{session_id}")
def session_documents_status(
    session_id: str,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """Get the processing status of all documents in a session."""
    from models.session import Session as DbSession
    sess = db.query(DbSession).filter(DbSession.id == session_id).first()
    if not sess or sess.user_id != user_id:
        raise HTTPException(status_code=403, detail="Access denied")

    docs = get_documents_by_session(db, session_id)
    return {
        "session_id": session_id,
        "documents": [
            {
                "file_id": doc.id,
                "filename": doc.filename,
                "status": doc.status,
                "error_message": doc.error_message,
                "chunk_count": doc.chunk_count,
                "created_at": str(doc.created_at) if doc.created_at else None,
            }
            for doc in docs
        ],
    }


@app.on_event("shutdown")
async def shutdown_event():
    """Close RabbitMQ connection on app shutdown."""
    await close_rabbitmq()

# ===========================
# Sessions API
# ===========================
@app.get("/sessions")
def sessions(user_id: str = Depends(get_current_user_id), db: Session = Depends(get_db)):
    return get_sessions(db, user_id)


@app.get("/messages/{session_id}")
def messages(
    session_id: str,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    from models.session import Session as DbSession
    sess = db.query(DbSession).filter(DbSession.id == session_id).first()
    if not sess or sess.user_id != user_id:
        raise HTTPException(status_code=403, detail="Access denied")

    msgs = get_messages(db, session_id)
    return [{"role": m.role, "content": m.content} for m in msgs]


# ===========================
# Cross-Session Memory API
# ===========================
from redis_client import get_user_memory, clear_user_memory


@app.get("/memory")
def get_memory(user_id: str = Depends(get_current_user_id)):
    """Get the user's cross-session memory keywords."""
    memories = get_user_memory(user_id)
    return {"user_id": user_id, "memories": memories, "count": len(memories)}


@app.delete("/memory")
def delete_memory(user_id: str = Depends(get_current_user_id)):
    """Clear all cross-session memory for the user."""
    clear_user_memory(user_id)
    return {"message": "Memory cleared", "user_id": user_id}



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
    # Retrieve query params first
    token = websocket.query_params.get("token")
    session_id = websocket.query_params.get("session_id") or str(uuid.uuid4())
    thread_id = websocket.query_params.get("thread_id", "default")
    file_id = websocket.query_params.get("file_id")

    if not token:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing authentication token")
        return

    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        user_id = payload.get("sub")
        if not user_id:
            await websocket.accept()
            await websocket.close(code=1008, reason="Invalid token")
            return
    except jwt.PyJWTError:
        await websocket.accept()
        await websocket.close(code=1008, reason="Invalid token")
        return

    await websocket.accept()

    setup_db = SessionLocal()
    try:
        from models.session import Session as DbSession
        existing_sess = setup_db.query(DbSession).filter(DbSession.id == session_id).first()
        if existing_sess:
            if existing_sess.user_id != user_id:
                await websocket.close(code=1008, reason="Access denied to session")
                return
        else:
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
                for tok in chat_stream(transcript, session_id, file_id, user_id=user_id):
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

                if token.startswith("[STATUS:") and token.endswith("]"):
                    if websocket.client_state == WebSocketState.CONNECTED:
                        await safe_send_json(websocket, {"type": "llm_token", "text": token})
                    continue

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
async def chat_stream_api(
    req: ChatRequest,
    user_id: str = Depends(get_current_user_id),
):
    # Verify session ownership first if it exists
    db_verify = SessionLocal()
    try:
        from models.session import Session as DbSession
        existing_sess = db_verify.query(DbSession).filter(DbSession.id == req.session_id).first()
        if existing_sess and existing_sess.user_id != user_id:
            raise HTTPException(status_code=403, detail="Access denied to session")
    finally:
        db_verify.close()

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
            for piece in chat_stream(req.message, req.session_id, req.file_id, user_id=user_id):
                if piece.startswith("[STATUS:") and piece.endswith("]"):
                    yield piece
                    continue
                full_reply += piece
                yield piece
        finally:
            try:
                create_message(db, req.session_id, user_id, "ai", full_reply)
            except Exception as e:
                print("DB post-save error:", e)
            db.close()

    return StreamingResponse(event_generator(), media_type="text/plain")