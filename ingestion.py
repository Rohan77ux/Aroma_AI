"""Upload validation and database-backed job dispatch."""

import asyncio
import io
from pathlib import Path
import uuid
import zipfile

from db import SessionLocal
from models.document import Document, DocumentStatus as Status
from crud.session import create_session
from minio_client import upload_file, delete_file
from rag_services import calculate_bytes_hash
from rag_rabbitmq.producer import publish_pdf_job

MAX_FILE = 10 * 1024**2


def validate(name, data):
    if not 0 < len(data) <= MAX_FILE or len(name) > 200:
        raise ValueError("Choose a nonempty file up to 10 MB with a shorter name")
    ext = Path(name).suffix.lower()
    if ext == ".txt":
        if (
            b"\0" in data
            or not data.decode("utf-8-sig").strip()
            or len(data) > 1_000_000
        ):
            raise ValueError("Choose a UTF-8 text file up to 1 MB")
    elif ext == ".pdf" and data.startswith(b"%PDF-"):
        pass
    elif ext == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if (
                "word/document.xml" not in archive.namelist()
                or len(archive.infolist()) > 1000
                or sum(i.file_size for i in archive.infolist()) > 25 * 1024**2
            ):
                raise ValueError("Unsupported DOCX")
    else:
        raise ValueError("Choose a PDF, TXT or DOCX file")
    return ext


def reserve(name, data, session_id, user_id):
    ext = validate(name, data)
    digest = calculate_bytes_hash(data)
    with SessionLocal() as db:
        create_session(db, session_id, user_id)
        # Serialize competing uploads for this chat, including completed-file checks.
        from models.session import Session

        db.query(Session).filter_by(
            id=session_id, user_id=user_id
        ).with_for_update().one()
        existing = (
            db.query(Document)
            .filter_by(session_id=session_id, file_hash=digest)
            .filter(Document.status != Status.FAILED)
            .first()
        )
        if existing:
            return {
                "file_id": existing.id,
                "status": existing.status,
                "duplicate": True,
            }
        file_id = str(uuid.uuid4())
        key = upload_file(file_id, ext, data)
        db.add(
            Document(
                id=file_id,
                filename=name,
                session_id=session_id,
                file_hash=digest,
                file_path=key,
                status=Status.UPLOADED,
            )
        )
        try:
            db.commit()
        except Exception:
            db.rollback()
            delete_file(key)
            raise
        return {"file_id": file_id, "status": Status.UPLOADED}


async def dispatch(file_id):
    with SessionLocal() as db:
        doc = db.get(Document, file_id)
        if not doc or doc.status != Status.UPLOADED:
            return doc.status if doc else Status.FAILED
        args = (doc.id, doc.file_path, doc.filename, doc.session_id)
    try:
        await asyncio.wait_for(publish_pdf_job(*args), 10)
        target = Status.QUEUED
    except Exception:
        target = Status.FAILED
    with SessionLocal() as db:
        fields = {"status": target}
        if target == Status.FAILED:
            fields["error_message"] = "Could not queue the file. Try again."
        db.query(Document).filter_by(id=file_id, status=Status.UPLOADED).update(fields)
        db.commit()
        return db.get(Document, file_id).status
