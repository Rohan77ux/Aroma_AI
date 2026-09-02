"""
RAG PDF Worker — consumes PDF processing jobs from RabbitMQ.

Run as a standalone process:
    python -m workers.rag_pdf_worker

Each job:
  1. Receives metadata from the pdf_processing queue
  2. Updates document status → PROCESSING
  3. Calls the existing RAG pipeline (rag_services.process_document)
  4. On success → status COMPLETED, ACK the message
  5. On failure → status FAILED, NACK (no requeue to avoid infinite loops)

Uses prefetch_count=1 so each worker processes one PDF at a time.
Multiple workers can be started for horizontal scaling.
"""

import asyncio
import functools
import json
import logging
import os
import signal
import sys

import aio_pika
from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from db import SessionLocal
from crud.document import update_document_status
from models.document import DocumentStatus
from rag_services import process_document, check_duplicate

# ===========================
# Configuration
# ===========================
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")
RAG_EXCHANGE = os.getenv("RAG_RABBITMQ_EXCHANGE", "pdf_exchange")
RAG_QUEUE = os.getenv("RAG_RABBITMQ_QUEUE", "pdf_processing")
RAG_ROUTING_KEY = os.getenv("RAG_RABBITMQ_ROUTING_KEY", "pdf.process")
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")

# ===========================
# Logging
# ===========================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("rag_pdf_worker")


# ===========================
# Message handler
# ===========================
async def process_message(message: aio_pika.abc.AbstractIncomingMessage) -> None:
    """
    Process a single PDF job from RabbitMQ.

    IMPORTANT: The message is only ACKed after successful processing.
    On failure, the message is NACKed (without requeue).
    """
    body = json.loads(message.body.decode())

    file_id = body["file_id"]
    object_key = body.get("object_key")       # New MinIO-based messages
    file_path = body.get("file_path")          # Legacy local-path messages
    filename = body["filename"]
    session_id = body["session_id"]

    logger.info(
        "Received job: file_id=%s, filename=%s, session_id=%s, object_key=%s",
        file_id,
        filename,
        session_id,
        object_key or "(legacy: %s)" % file_path,
    )

    db = SessionLocal()
    local_tmp_path = None  # Track temp file for cleanup
    try:
        # ── Mark as PROCESSING ──
        update_document_status(db, file_id, DocumentStatus.PROCESSING)
        logger.info("Status → PROCESSING: %s", file_id)

        # ── Get the file (MinIO or legacy local path) ──
        if object_key:
            # Download from MinIO to a temp file
            from minio_client import download_file
            local_tmp_path = await asyncio.to_thread(download_file, object_key)
            file_path_to_process = local_tmp_path
        elif file_path:
            # Legacy fallback: file is on local disk
            if not os.path.isabs(file_path):
                file_path = os.path.join(PROJECT_ROOT, file_path)
            if not os.path.exists(file_path):
                raise FileNotFoundError(f"PDF file not found: {file_path}")
            file_path_to_process = file_path
        else:
            raise ValueError("Message has neither object_key nor file_path")

        # ── Run the existing RAG pipeline in a separate thread ──
        from rag_services import calculate_file_hash
        from qdrant_client import QdrantClient as _QdrantClient

        file_hash = await asyncio.to_thread(calculate_file_hash, file_path_to_process)

        # ── Check for duplicates in Qdrant (guard against re-queued messages) ──
        _qdrant = _QdrantClient(url=QDRANT_URL)
        existing_file_id = await asyncio.to_thread(check_duplicate, _qdrant, file_hash, session_id)
        if existing_file_id:
            logger.info(
                "⏭️  Duplicate detected (already in Qdrant): file_id=%s, existing=%s",
                file_id,
                existing_file_id,
            )
            update_document_status(
                db, file_id, DocumentStatus.COMPLETED,
                chunk_count=0,
            )
            await message.ack()
            return

        chunk_count = await asyncio.to_thread(
            functools.partial(
                process_document,
                file_path=file_path_to_process,
                file_id=file_id,
                session_id=session_id,
                file_hash=file_hash,
                qdrant_url=QDRANT_URL,
            )
        )

        # ── Mark as COMPLETED ──
        update_document_status(
            db, file_id, DocumentStatus.COMPLETED, chunk_count=chunk_count
        )
        logger.info(
            "✅ COMPLETED: file_id=%s, filename=%s, chunks=%d",
            file_id,
            filename,
            chunk_count,
        )

        # ── ACK only after success ──
        await message.ack()

    except Exception as e:
        logger.error("❌ FAILED: file_id=%s, error=%s", file_id, str(e), exc_info=True)

        # ── Mark as FAILED ──
        try:
            update_document_status(
                db, file_id, DocumentStatus.FAILED, error_message=str(e)
            )
        except Exception as db_err:
            logger.error("Failed to update DB status: %s", db_err)

        # ── NACK without requeue to avoid infinite retry loops ──
        await message.nack(requeue=False)

    finally:
        db.close()
        # Clean up temp file downloaded from MinIO
        if local_tmp_path and os.path.exists(local_tmp_path):
            try:
                os.unlink(local_tmp_path)
                logger.debug("Cleaned up temp file: %s", local_tmp_path)
            except OSError:
                pass


# ===========================
# Main consumer loop
# ===========================
async def main() -> None:
    """Connect to RabbitMQ and start consuming PDF jobs."""
    logger.info("Starting RAG PDF Worker...")
    logger.info("RabbitMQ URL: %s", RABBITMQ_URL)
    logger.info("Queue: %s", RAG_QUEUE)

    connection = await aio_pika.connect_robust(RABBITMQ_URL)

    async with connection:
        channel = await connection.channel()

        # Process multiple jobs concurrently per worker (I/O bound)
        await channel.set_qos(prefetch_count=10)

        # Declare exchange and queue (idempotent — same as producer)
        exchange = await channel.declare_exchange(
            RAG_EXCHANGE,
            aio_pika.ExchangeType.DIRECT,
            durable=True,
        )

        queue = await channel.declare_queue(RAG_QUEUE, durable=True)
        await queue.bind(exchange, routing_key=RAG_ROUTING_KEY)

        logger.info("✅ Connected. Waiting for PDF jobs...")

        # Start consuming — process_message handles ACK/NACK
        await queue.consume(process_message)

        # Keep running until interrupted
        stop_event = asyncio.Event()

        def _shutdown(*_):
            logger.info("Shutdown signal received. Stopping worker...")
            stop_event.set()

        loop = asyncio.get_event_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, _shutdown)

        await stop_event.wait()

    logger.info("Worker stopped.")


if __name__ == "__main__":
    asyncio.run(main())
