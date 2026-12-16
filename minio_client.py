"""
MinIO Client — object storage for uploaded documents.

Provides upload/download/delete helpers for the RAG pipeline.
Files are stored as: docs/{file_id}{ext}  (e.g., docs/abc123.pdf)
"""

import io
import os
import logging
import tempfile

from dotenv import load_dotenv
from minio import Minio
from minio.error import S3Error

load_dotenv()

logger = logging.getLogger(__name__)

# ===========================
# Configuration
# ===========================
MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT", "localhost:9000")
MINIO_ACCESS_KEY = os.environ["MINIO_ACCESS_KEY"]
MINIO_SECRET_KEY = os.environ["MINIO_SECRET_KEY"]
MINIO_BUCKET = os.getenv("MINIO_BUCKET", "aroma-docs")

# ===========================
# Client singleton
# ===========================
if os.getenv("AROMA_ENV") == "production" and os.getenv("MINIO_SECURE") != "true":
    raise RuntimeError("Production storage requires MINIO_SECURE=true")
minio_client = Minio(
    MINIO_ENDPOINT,
    access_key=MINIO_ACCESS_KEY,
    secret_key=MINIO_SECRET_KEY,
    secure=os.getenv("MINIO_SECURE", "false").lower() == "true",
)


def ensure_bucket() -> None:
    """Create the bucket if it doesn't exist (idempotent)."""
    try:
        if not minio_client.bucket_exists(MINIO_BUCKET):
            minio_client.make_bucket(MINIO_BUCKET)
            logger.info("Created MinIO bucket: %s", MINIO_BUCKET)
        else:
            logger.info("MinIO bucket already exists: %s", MINIO_BUCKET)
    except S3Error as e:
        logger.error("MinIO bucket check/creation failed: %s", e)
        raise


def upload_file(file_id: str, ext: str, file_data: bytes) -> str:
    """
    Upload file bytes to MinIO.

    Returns the object key (e.g., 'docs/abc123.pdf').
    """
    object_key = f"docs/{file_id}{ext}"

    minio_client.put_object(
        MINIO_BUCKET,
        object_key,
        io.BytesIO(file_data),
        length=len(file_data),
        content_type=_content_type(ext),
    )

    logger.info("Uploaded to MinIO: %s (%d bytes)", object_key, len(file_data))
    return object_key


def download_file(object_key: str) -> str:
    """
    Download an object from MinIO to a temporary file.

    Returns the local temp file path. Caller is responsible
    for cleaning up the file after processing.
    """
    # Determine extension from object key
    ext = os.path.splitext(object_key)[1] or ".pdf"

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
    try:
        response = minio_client.get_object(MINIO_BUCKET, object_key)
        for chunk in response.stream(32 * 1024):
            tmp.write(chunk)
        tmp.close()
        response.close()
        response.release_conn()

        logger.info("Downloaded from MinIO: %s → %s", object_key, tmp.name)
        return tmp.name
    except Exception:
        tmp.close()
        os.unlink(tmp.name)
        raise


def delete_file(object_key: str) -> None:
    """Delete an object from MinIO."""
    try:
        minio_client.remove_object(MINIO_BUCKET, object_key)
        logger.info("Deleted from MinIO: %s", object_key)
    except S3Error as e:
        logger.warning("MinIO delete failed for %s: %s", object_key, e)


def _content_type(ext: str) -> str:
    """Map file extension to MIME type."""
    return {
        ".pdf": "application/pdf",
        ".txt": "text/plain",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }.get(ext, "application/octet-stream")
