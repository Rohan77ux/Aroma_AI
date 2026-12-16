"""Acknowledge durable ingestion jobs after persisting their terminal state."""

import asyncio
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
from models.document import DocumentStatus


# ===========================
# Configuration
# ===========================
RABBITMQ_URL = os.environ["RABBITMQ_URL"]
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
async def run_index(file_id, key):
    from minio_client import download_file

    path = await asyncio.to_thread(download_file, key)
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "workers.index_document",
            file_id,
            path,
            cwd=PROJECT_ROOT,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            output, _ = await asyncio.wait_for(proc.communicate(), 180)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if proc.returncode:
            raise ValueError("Indexing failed")
        return int(output.strip().splitlines()[-1])
    finally:
        os.unlink(path)


async def process_message(message):
    from models.document import Document

    try:
        file_id = json.loads(message.body)["file_id"]
        if not isinstance(file_id, str):
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        await message.reject(requeue=False)
        return

    try:
        with SessionLocal() as db:
            doc = db.query(Document).filter_by(id=file_id).with_for_update().first()
            if not doc or doc.status in (
                DocumentStatus.COMPLETED,
                DocumentStatus.FAILED,
            ):
                await message.ack()
                return
            if doc.status == DocumentStatus.PROCESSING and not message.redelivered:
                await message.ack()
                return
            key = doc.file_path
            doc.status = DocumentStatus.PROCESSING
            db.commit()
        for attempt in range(3):
            try:
                count = await run_index(file_id, key)
                if count < 1:
                    raise ValueError()
                values = dict(
                    status=DocumentStatus.COMPLETED,
                    chunk_count=count,
                    error_message=None,
                )
                break
            except Exception:
                if attempt == 2:
                    values = dict(
                        status=DocumentStatus.FAILED,
                        error_message="Could not index this file. Check its contents and retry.",
                    )
                else:
                    await asyncio.sleep(2**attempt)
        with SessionLocal() as db:
            db.query(Document).filter_by(
                id=file_id, status=DocumentStatus.PROCESSING
            ).update(values)
            db.commit()
        await message.ack()
    except Exception:
        logger.warning("Ingestion storage unavailable")
        await asyncio.sleep(3)
        if not message.processed:
            await message.nack(requeue=True)


# ===========================
# Main consumer loop
# ===========================
async def recover_uploads():
    """Republish upload intents left behind by a crash between SQL commit and publish."""
    from datetime import datetime, timedelta, timezone
    from ingestion import dispatch
    from models.document import Document

    while True:
        try:
            cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
            with SessionLocal() as db:
                ids = [row[0] for row in db.query(Document.id).filter(
                    Document.status == DocumentStatus.UPLOADED,
                    Document.created_at < cutoff, Document.file_path.like("docs/%")
                ).limit(50)]
            for file_id in ids:
                await dispatch(file_id)
        except Exception:
            logger.warning("Deferred recovery of pending uploads")
        await asyncio.sleep(60)


async def main() -> None:
    """Connect to RabbitMQ and start consuming PDF jobs."""
    logger.info("Starting RAG PDF Worker...")

    logger.info("Queue: %s", RAG_QUEUE)

    connection = await aio_pika.connect_robust(RABBITMQ_URL)

    async with connection:
        channel = await connection.channel()

        # Process multiple jobs concurrently per worker (I/O bound)
        await channel.set_qos(prefetch_count=2)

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

        recovery = asyncio.create_task(recover_uploads())
        try:
            await stop_event.wait()
        finally:
            recovery.cancel()
            await asyncio.gather(recovery, return_exceptions=True)

    logger.info("Worker stopped.")


if __name__ == "__main__":
    asyncio.run(main())
