import asyncio
import json
import logging
from fastapi import (
    FastAPI,
    UploadFile,
    File,
    Form,
    Depends,
    WebSocket,
    WebSocketDisconnect,
    Request,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse, JSONResponse
from starlette.websockets import WebSocketState
from pydantic import BaseModel
from typing import Optional, List
from sqlalchemy.orm import Session
import os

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
    SpeakWebSocketEvents,
    LiveOptions,
    SpeakWSOptions,
)

from Agent.agent import chat_stream
from db import SessionLocal
from crud.session import create_session, get_sessions
from crud.message import create_message, get_messages
from qdrant_client.models import VectorParams, Distance

# RAG services & RabbitMQ producer
from ingestion import MAX_FILE, reserve, dispatch
from minio_client import ensure_bucket
from rag_rabbitmq.producer import close as close_rabbitmq
from crud.document import (
    get_document,
    get_documents_by_session,
)
from models.document import DocumentStatus
from fastapi import HTTPException, status
from crud.user import create_user, get_user_by_email, verify_password
from models.user import User


logger = logging.getLogger(__name__)

from security import (
    get_current_user_id,
    get_current_user,
    _decode_token,
    _set_auth_cookies,
    _clear_auth_cookies,
    issue_pair,
    revoke,
    limit,
    redis_client,
    COOKIE_SECURE,
)
from pydantic import EmailStr, Field, field_validator
from sqlalchemy.exc import IntegrityError, OperationalError
from redis.exceptions import RedisError


class AuthRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=72)
    remember_me: bool = False

    @field_validator("password")
    @classmethod
    def password_bytes(cls, value):
        if len(value.encode()) > 72:
            raise ValueError("Password exceeds 72 UTF-8 bytes")
        return value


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


@app.exception_handler(RequestValidationError)
async def invalid_input(request, exc):
    # Validation responses must never echo password or file fields.
    field = str(exc.errors()[0]["loc"][-1]) if exc.errors() and exc.errors()[0]["loc"] else ""
    hint = {"email": "Enter a valid email address.",
            "password": "Check your password. The maximum is 72 UTF-8 bytes.",
            "url": "Use an approved HTTPS integration URL."}
    return JSONResponse({"detail": hint.get(field, "Check the submitted fields.")}, status_code=422)



@app.exception_handler(OperationalError)
async def database_unavailable(request, exc):
    return JSONResponse(
        {"detail": "Database unavailable. Please retry."}, status_code=503
    )


@app.exception_handler(RedisError)
async def redis_unavailable(request, exc):
    return JSONResponse(
        {"detail": "Session service unavailable. Please retry."}, status_code=503
    )


@app.middleware("http")
async def request_limits(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if origin and origin not in CORS_ORIGINS:
            return JSONResponse({"detail": "Untrusted origin"}, status_code=403)
        length = request.headers.get("content-length")
        if request.url.path == "/upload" and not length:
            return JSONResponse({"detail": "Upload size required"}, status_code=411)
        cap = 32 * 1024**2 if request.url.path == "/upload" else 128 * 1024
        if length and (len(length) > 10 or not length.isdecimal() or int(length) > cap):
            return JSONResponse({"detail": "Request too large"}, status_code=413)
    return await call_next(request)


# ===========================
# MCP Router
# ===========================
from mcp_client.router import mcp_router
from mcp_client.gmail import router as gmail_router

app.include_router(mcp_router)
app.include_router(gmail_router)

# ===========================
# CORS
# ===========================
FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "http://localhost:3000")
CORS_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]
if COOKIE_SECURE:
    if not FRONTEND_ORIGIN.startswith("https://"):
        raise RuntimeError("Set an HTTPS FRONTEND_ORIGIN with secure cookies")
    CORS_ORIGINS = []
if FRONTEND_ORIGIN not in CORS_ORIGINS:
    CORS_ORIGINS.append(FRONTEND_ORIGIN)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,  # must be explicit for credentials
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ===========================
# Request schema
# ===========================
class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=12000)
    session_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    file_id: Optional[str] = None
    regenerate: bool = False

    @field_validator("message")
    @classmethod
    def reject_blank(cls, value):
        if not value.strip():
            raise ValueError("Enter a question")
        return value


from storage import vector_client

qdrant_client = vector_client()


@app.on_event("startup")
def startup():
    # Ensure Qdrant collection exists
    redis_client.ping()
    if not qdrant_client.collection_exists("docs"):
        qdrant_client.create_collection(
            collection_name="docs",
            vectors_config=VectorParams(
                size=1536,
                distance=Distance.COSINE,
            ),
        )

    # Ensure MinIO bucket exists
    ensure_bucket()


@app.get("/")
def home():
    return {"message": "Backend is running!", "docs": "/docs"}


@app.post("/auth/signup")
def signup(req: AuthRequest, request: Request, db: Session = Depends(get_db)):
    limit("signup", request.client.host, 8)
    if len(req.password) < 10:
        raise HTTPException(422, "Use at least 10 characters")
    if get_user_by_email(db, req.email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )
    try:
        user = create_user(db, req.email, req.password)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Email already registered")
    token_data = {"sub": user.id, "email": user.email}
    access, refresh = issue_pair(token_data, req.remember_me)

    response = JSONResponse(
        content={
            "email": user.email,
            "user_id": user.id,
            "remember_me": req.remember_me,
        }
    )
    _set_auth_cookies(response, access, refresh, remember_me=req.remember_me)
    return response


@app.post("/auth/signin")
def signin(req: AuthRequest, request: Request, db: Session = Depends(get_db)):
    limit("signin", request.client.host, 15)
    user = get_user_by_email(db, req.email)
    if not user or not verify_password(req.password, str(user.hashed_password)):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
    token_data = {"sub": user.id, "email": user.email}
    access, refresh = issue_pair(token_data, req.remember_me)

    response = JSONResponse(
        content={
            "email": user.email,
            "user_id": user.id,
            "remember_me": req.remember_me,
        }
    )
    _set_auth_cookies(response, access, refresh, remember_me=req.remember_me)
    return response


@app.post("/auth/refresh")
def refresh_token(request: Request):
    """Issue a new access token using the refresh token cookie."""
    token = request.cookies.get("refresh_token")
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token missing",
        )

    limit("refresh", request.client.host, 60)
    payload = _decode_token(token, expected_type="refresh")
    # A refresh token can be spent only once, even with concurrent requests.
    if not revoke(payload, once=True):
        raise HTTPException(401, "Session already refreshed")
    remember = payload.get("remember", False)
    access, refresh = issue_pair(
        {"sub": payload["sub"], "email": payload["email"]},
        remember,
        payload["exp"],
        payload["sid"],
    )
    response = JSONResponse({"message": "Token refreshed"})
    _set_auth_cookies(response, access, refresh, remember)
    return response


@app.post("/auth/logout")
def logout(request: Request):
    response = JSONResponse({"message": "Logged out"})
    for kind in ("access", "refresh"):
        token = request.cookies.get(kind + "_token")
        if token:
            try:
                revoke(_decode_token(token, kind), family=True)
            except HTTPException:
                pass
    _clear_auth_cookies(response)
    return response


@app.get("/auth/me")
def auth_me(user: dict = Depends(get_current_user)):
    """Check if the current session is valid. Used by frontend on page load."""
    return {"user_id": user["user_id"], "email": user["email"], "authenticated": True}


class ReauthRequest(BaseModel):
    password: str


@app.post("/auth/reauthenticate")
def reauthenticate(
    req: ReauthRequest,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Verify password before allowing sensitive actions (e.g. shared device confirmation)."""
    limit("reauth", user["user_id"], 10)
    db_user = db.query(User).filter(User.id == user["user_id"]).first()
    if not db_user or not verify_password(req.password, str(db_user.hashed_password)):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect password",
        )
    return {"status": "verified", "message": "Re-authentication successful"}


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
    await asyncio.to_thread(limit, "upload", user_id, 12)
    if len(files) > 5:
        raise HTTPException(413, "Choose at most five files")
    await asyncio.to_thread(create_session, db, session_id, user_id)
    db.close()
    results = []
    for file in files:
        name = os.path.basename(file.filename or "")
        try:
            data = await file.read(MAX_FILE + 1)
            result = await asyncio.to_thread(reserve, name, data, session_id, user_id)
            if result["status"] == DocumentStatus.UPLOADED:
                result["status"] = await dispatch(result["file_id"])
        except HTTPException:
            raise
        except Exception:
            result = {
                "status": "FAILED",
                "error": "Check file format, size and storage availability.",
            }
        results.append({"filename": name, **result})
    return {"files": results}


@app.get("/upload/status/{file_id}")
def document_status(
    file_id: str,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """Get the processing status of a single document."""
    doc = get_document(db, file_id)
    if not doc:
        raise HTTPException(404, "Document not found")

    # Verify session ownership
    from models.session import Session as DbSession

    sess = db.query(DbSession).filter(DbSession.id == doc.session_id).first()
    if not sess or sess.user_id != user_id:
        raise HTTPException(status_code=403, detail="Access denied")

    return {
        "file_id": doc.id,
        "filename": doc.filename,
        "status": doc.status,
        "error_message": "Processing failed"
        if doc.status == DocumentStatus.FAILED
        else None,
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
                "error_message": "Processing failed"
                if doc.status == DocumentStatus.FAILED
                else None,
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
def sessions(
    user_id: str = Depends(get_current_user_id), db: Session = Depends(get_db)
):
    return get_sessions(db, user_id)


@app.get("/messages/{session_id}")
def messages(
    session_id: str,
    before: int | None = None,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    from models.session import Session as DbSession

    sess = db.query(DbSession).filter(DbSession.id == session_id).first()
    if not sess or sess.user_id != user_id:
        raise HTTPException(status_code=403, detail="Access denied")

    msgs = get_messages(db, session_id, before=before)
    return [{"id": m.id, "role": m.role, "content": m.content} for m in msgs]


@app.delete("/sessions")
def clear_sessions(
    user_id: str = Depends(get_current_user_id), db: Session = Depends(get_db)
):
    from models.session import Session as Conversation
    from minio_client import minio_client, MINIO_BUCKET
    from qdrant_client.models import Filter, FieldCondition, MatchValue

    owned = db.query(Conversation).filter_by(user_id=user_id).with_for_update().all()
    for chat in owned:
        docs = get_documents_by_session(db, chat.id)
        if any(d.status not in ("COMPLETED", "FAILED") for d in docs):
            raise HTTPException(409, "Wait for active uploads to finish")
    try:
        for chat in owned:
            docs = get_documents_by_session(db, chat.id)
            if docs:
                qdrant_client.delete(
                    "docs",
                    points_selector=Filter(
                        must=[
                            FieldCondition(
                                key="metadata.session_id",
                                match=MatchValue(value=chat.id),
                            )
                        ]
                    ),
                    wait=True,
                )
            for doc in docs:
                minio_client.remove_object(MINIO_BUCKET, doc.file_path)
                db.delete(doc)
            redis_client.delete(
                f"chat_summary:{user_id}:{chat.id}",
                f"chat_summary:{chat.id}",
                f"chat:{chat.id}",
            )
            db.delete(chat)
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(
            503, "Deletion incomplete. Retry to finish clearing history."
        )
    return {"removed": len(owned)}


def ready_files(db, session_id, user_id):
    from models.session import Session as Conversation

    if not db.query(Conversation).filter_by(id=session_id, user_id=user_id).first():
        raise HTTPException(403, "Conversation unavailable")
    return tuple(
        d.id
        for d in get_documents_by_session(db, session_id)
        if d.status == DocumentStatus.COMPLETED
    )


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

DEEPGRAM_API_KEY = os.environ["DEEPGRAM_API_KEY"]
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
    session_id = websocket.query_params.get("session_id", "")
    response_mode = websocket.query_params.get("response_mode", "chat")
    if response_mode not in {"chat", "voice"}:
        await websocket.close(code=1008)
        return
    token = websocket.cookies.get("access_token")
    if not token or websocket.headers.get("origin") not in CORS_ORIGINS:
        await websocket.close(code=1008)
        return
    try:
        user_id = (await asyncio.to_thread(_decode_token, token))["sub"]
        limit("voice", user_id, 10)
        with SessionLocal() as db:
            create_session(db, session_id, user_id)
    except Exception:
        await websocket.close(code=1008)
        return
    if voice_slots.locked():
        await websocket.close(code=1013)
        return
    async with voice_slots:
        await run_voice(websocket, token, session_id, user_id, response_mode)


voice_slots = asyncio.Semaphore(8)


async def run_voice(websocket, token, session_id, user_id, response_mode="voice"):
    response_mode = websocket.query_params.get("response_mode", response_mode)
    await websocket.accept()
    fragments = []
    audio_ready = asyncio.Event()
    audio_ready.set()
    current_turn_task: Optional[asyncio.Task] = None
    turn_generation_id: int = 0

    async def cancel_active_turn():
        nonlocal current_turn_task, turn_generation_id
        turn_generation_id += 1
        if current_turn_task and not current_turn_task.done():
            current_turn_task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(current_turn_task), timeout=0.1)
            except (asyncio.CancelledError, Exception):
                pass
            current_turn_task = None

        audio_ready.clear()
        await speak_connection.clear()
        # Drain queued TTS audio so the browser stops receiving previous audio
        while not tts_audio_queue.empty():
            try:
                tts_audio_queue.get_nowait()
                tts_audio_queue.task_done()
            except Exception:
                break

        if websocket.client_state == WebSocketState.CONNECTED:
            await safe_send_json(websocket, {"type": "turn_cancelled"})

    # -----------------------------------------------------
    # 1. Deepgram Live STT & Streaming TTS connections
    # -----------------------------------------------------
    dg_connection = deepgram.listen.asynclive.v("1")
    tts_audio_queue: asyncio.Queue = asyncio.Queue(maxsize=128)
    speak_connection = deepgram.speak.asyncwebsocket.v("1")

    async def dispatch_utterance():
        nonlocal current_turn_task, turn_generation_id
        if not fragments:
            return
        transcript = " ".join(fragments).strip()
        fragments.clear()
        if not transcript:
            return
        limit("chat", user_id, 30)
        if turn_generation_id:
            await cancel_active_turn()

        turn_generation_id += 1
        this_gen_id = turn_generation_id
        current_turn_task = asyncio.create_task(
            handle_user_utterance(transcript, this_gen_id)
        )

    async def on_transcript(self, result, **kwargs):
        try:
            alt = result.channel.alternatives[0]
            transcript = alt.transcript
            if result.is_final and transcript.strip():
                fragments.append(transcript.strip())
            if sum(map(len, fragments)) > 12000:
                fragments.clear()
                await websocket.close(code=1009)
                return
            if result.is_final and getattr(result, "speech_final", True) and fragments:
                await dispatch_utterance()
        except (RedisError, HTTPException):
            await websocket.close(code=1008)
        except Exception:
            logger.warning("Voice event interrupted")

    async def on_utterance_end(self, utterance_end, **kwargs):
        try:
            if fragments:
                await dispatch_utterance()
        except (RedisError, HTTPException):
            await websocket.close(code=1008)
        except Exception:
            logger.warning("Voice event interrupted")

    async def on_stt_error(self, error, **kwargs):
        logger.warning("Voice event interrupted")

    dg_connection.on(LiveTranscriptionEvents.Transcript, on_transcript)
    dg_connection.on(LiveTranscriptionEvents.UtteranceEnd, on_utterance_end)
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
        utterance_end_ms="1000",
    )

    async def on_tts_audio(self, data, **kwargs):
        if audio_ready.is_set():
            await tts_audio_queue.put((turn_generation_id, data))

    async def on_cleared(self, **kwargs):
        audio_ready.set()

    async def on_tts_flushed(self, **kwargs):
        # Marks "this sentence's audio is fully sent" for the writer task
        await tts_audio_queue.put((turn_generation_id, None))

    async def on_tts_error(self, error, **kwargs):
        logger.warning("Voice event interrupted")

    speak_connection.on(SpeakWebSocketEvents.Cleared, on_cleared)
    speak_connection.on(SpeakWebSocketEvents.AudioData, on_tts_audio)
    speak_connection.on(SpeakWebSocketEvents.Flushed, on_tts_flushed)
    speak_connection.on(SpeakWebSocketEvents.Error, on_tts_error)

    tts_options = SpeakWSOptions(
        model="aura-asteria-en",
        encoding="linear16",
        sample_rate=16000,
    )
    stt_started, tts_started = await asyncio.gather(
        dg_connection.start(stt_options),
        speak_connection.start(tts_options),
    )
    if not stt_started or not tts_started:
        if stt_started:
            await dg_connection.finish()
        if tts_started:
            await speak_connection.finish()
        await websocket.close(code=1011, reason="Could not start Deepgram voice service")
        return

    # -----------------------------------------------------
    # 3. Writer task — forwards finished TTS audio to the browser
    # -----------------------------------------------------
    async def audio_writer():
        while True:
            generation, chunk = await tts_audio_queue.get()
            tts_audio_queue.task_done()
            if generation != turn_generation_id or not audio_ready.is_set():
                continue

            if websocket.client_state != WebSocketState.CONNECTED:
                break

            try:
                if chunk is None:
                    await safe_send_json(websocket, {"type": "tts_chunk_end"})
                else:
                    await safe_send_bytes(websocket, chunk)
            except Exception:
                break

    writer_task = asyncio.create_task(audio_writer())

    # -----------------------------------------------------
    # 4. One full turn: transcript -> LangGraph agent -> streaming TTS
    # -----------------------------------------------------
    async def handle_user_utterance(transcript: str, gen_id: int):
        nonlocal turn_generation_id
        gen = None
        try:
            if gen_id != turn_generation_id:
                return

            if websocket.client_state == WebSocketState.CONNECTED:
                await safe_send_json(
                    websocket, {"type": "user_transcript", "text": transcript}
                )

            def _prepare_turn():
                with SessionLocal() as db:
                    files = ready_files(db, session_id, user_id)
                    create_message(db, session_id, user_id, "user", transcript)
                    return files

            ready = await asyncio.to_thread(_prepare_turn)
            full_reply = ""
            await asyncio.wait_for(audio_ready.wait(), timeout=5)
            sentence_buffer = ""

            # chat_stream with voice_mode=True ensures short, crisp 2-3 sentence speech output
            def _run_agent():
                for tok in chat_stream(
                    transcript,
                    session_id,
                    user_id=user_id,
                    has_session_docs=bool(ready),
                    ready_ids=ready,
                    voice_mode=True,
                ):
                    yield tok

            loop = asyncio.get_event_loop()
            gen = _run_agent()

            def _next_token():
                try:
                    return next(gen)
                except StopIteration:
                    return None

            while True:
                # Stop immediately if superseded by a newer question or cancelled
                if gen_id != turn_generation_id or asyncio.current_task().cancelled():
                    break

                token = await loop.run_in_executor(None, _next_token)
                if token is None or gen_id != turn_generation_id:
                    break

                if token.startswith("[STATUS:") and token.endswith("]"):
                    if websocket.client_state == WebSocketState.CONNECTED:
                        await safe_send_json(
                            websocket, {"type": "llm_token", "text": token}
                        )
                    continue

                full_reply += token
                sentence_buffer += token

                if websocket.client_state == WebSocketState.CONNECTED:
                    await safe_send_json(
                        websocket, {"type": "llm_token", "text": token}
                    )

                # Flush to TTS at sentence boundaries so audio streams immediately
                if response_mode == "voice" and sentence_buffer.rstrip().endswith((".", "!", "?", "\n")):
                    text_to_speak = sentence_buffer.strip()
                    if text_to_speak and gen_id == turn_generation_id:
                        try:
                            await speak_connection.send_text(text_to_speak)
                            await speak_connection.flush()
                        except Exception:
                            logger.warning("Voice event interrupted")
                    sentence_buffer = ""

            if response_mode == "voice" and sentence_buffer.strip() and gen_id == turn_generation_id:
                try:
                    await speak_connection.send_text(sentence_buffer.strip())
                    await speak_connection.flush()
                except Exception:
                    logger.warning("Voice event interrupted")

            if gen_id == turn_generation_id:
                def _save_ai_reply():
                    with SessionLocal() as save_db:
                        create_message(save_db, session_id, user_id, "ai", full_reply)

                await asyncio.to_thread(_save_ai_reply)

                if websocket.client_state == WebSocketState.CONNECTED:
                    await safe_send_json(
                        websocket, {"type": "agent_done", "text": full_reply}
                    )

        except asyncio.CancelledError:
            logger.info("Voice turn %d cancelled by user for new question", gen_id)
            return
        except Exception:
            logger.warning("Voice event interrupted")
            try:
                if (
                    gen_id == turn_generation_id
                    and websocket.client_state == WebSocketState.CONNECTED
                ):
                    await safe_send_json(
                        websocket,
                        {
                            "type": "error",
                            "message": "Voice interrupted. Please retry.",
                        },
                    )
            except Exception:
                pass
        finally:
            if gen:
                try:
                    gen.close()
                except Exception:
                    pass

    # -----------------------------------------------------
    # 5. Receive loop — raw mic audio in, forwarded to Deepgram STT
    # -----------------------------------------------------
    loop_time = asyncio.get_running_loop().time
    await safe_send_json(websocket, {"type": "ready"})
    next_check = loop_time() + 10
    audio_budget = 256000.0
    last_audio_ts = loop_time()
    try:
        while True:
            try:
                message = await asyncio.wait_for(websocket.receive(), timeout=15)
            except asyncio.TimeoutError:
                message = {}
            if loop_time() >= next_check:
                try:
                    await asyncio.to_thread(_decode_token, token)
                except (HTTPException, RedisError):
                    await websocket.close(code=1008, reason="Session expired")
                    break
                next_check = loop_time() + 10

            if message.get("type") == "websocket.disconnect":
                break

            # Audio chunks (token bucket: 64 KB/s sustained, 256 KB burst)
            if message.get("bytes") is not None:
                chunk = message["bytes"]
                if len(chunk) > 65536:
                    await websocket.close(code=1009)
                    break
                now = loop_time()
                audio_budget = min(256000.0, audio_budget + (now - last_audio_ts) * 64000.0)
                last_audio_ts = now
                audio_budget -= len(chunk)
                if audio_budget < 0:
                    await websocket.close(code=1009)
                    break
                await dg_connection.send(chunk)
                continue

            # Control messages
            if message.get("text") is not None:
                try:
                    control = json.loads(message["text"])
                    if not isinstance(control, dict):
                        continue
                    if control.get("type") == "cancel_turn":
                        await cancel_active_turn()
                    elif control.get("type") == "end_of_audio":
                        await dg_connection.send(json.dumps({"type": "Finalize"}))
                    elif control.get("type") == "set_response_mode":
                        mode = control.get("mode")
                        if mode in {"chat", "voice"}:
                            response_mode = mode
                    elif control.get("type") == "close":
                        break
                except json.JSONDecodeError:
                    continue
    except WebSocketDisconnect:
        pass
    finally:
        if current_turn_task and not current_turn_task.done():
            current_turn_task.cancel()
        writer_task.cancel()
        try:
            await writer_task
        except (asyncio.CancelledError, Exception):
            pass

        try:
            await dg_connection.finish()
        except Exception:
            pass

        try:
            await speak_connection.finish()
        except Exception:
            pass


def prepare_chat(req, user_id):
    limit("chat", user_id, 30)
    with SessionLocal() as db:
        create_session(db, req.session_id, user_id)
        ready = ready_files(db, req.session_id, user_id)
        if req.file_id and req.file_id not in ready:
            raise HTTPException(409, "Document is not ready in this conversation")
        if req.regenerate:
            last = get_messages(db, req.session_id, limit=2)
            if (
                len(last) != 2
                or last[0].role != "user"
                or last[1].role != "ai"
                or last[0].content != req.message
            ):
                raise HTTPException(409, "Reload the conversation before regenerating")
            return ready, last[1].id
        create_message(db, req.session_id, user_id, "user", req.message)
        return ready, None


def save_reply(session_id, user_id, reply, replace_id):
    from models.message import Message

    with SessionLocal() as db:
        ready_files(db, session_id, user_id)
        if replace_id is None:
            create_message(db, session_id, user_id, "ai", reply)
        else:
            row = (
                db.query(Message)
                .filter_by(
                    session_id=session_id, user_id=user_id, id=replace_id, role="ai"
                )
                .one()
            )
            row.content = reply
            db.commit()


def event(kind, text=""):
    return json.dumps({"type": kind, "text": text}) + "\n"


chat_slots = asyncio.Semaphore(16)


@app.post("/chat/stream")
async def chat_stream_api(
    req: ChatRequest, request: Request, user_id: str = Depends(get_current_user_id)
):
    if chat_slots.locked():
        raise HTTPException(429, "Chat is busy. Try again shortly.")
    ready, replace_id = await asyncio.to_thread(prepare_chat, req, user_id)

    async def generate():
        async with chat_slots:
            async for data in stream():
                yield data

    async def stream():
        chunks = chat_stream(
            req.message,
            req.session_id,
            req.file_id,
            user_id=user_id,
            has_session_docs=bool(ready),
            ready_ids=ready,
        )
        reply = []
        try:
            while not await request.is_disconnected():
                piece = await asyncio.wait_for(asyncio.to_thread(next, chunks, None), timeout=120)
                if piece is None:
                    text = "".join(reply)
                    if not text.strip():
                        raise ValueError("Empty answer")
                    await asyncio.to_thread(
                        save_reply, req.session_id, user_id, text, replace_id
                    )
                    yield event("done")
                    return
                if piece.startswith("[STATUS:") and piece.endswith("]"):
                    yield event("status", piece[8:-1].strip())
                else:
                    reply.append(piece)
                    yield event("text", piece)
        except Exception:
            logger.warning("Chat generation interrupted")
            yield event("error", "Answer interrupted. Please try again.")
        finally:
            try:
                if hasattr(chunks, "close"):
                    chunks.close()
            except ValueError:
                pass  # A thread is still unwinding the provider request.

    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
