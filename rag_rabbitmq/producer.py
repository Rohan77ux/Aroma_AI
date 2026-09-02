"""
RabbitMQ Producer for RAG PDF processing jobs.

Publishes one persistent message per PDF into the pdf_exchange (direct)
with routing key pdf.process → consumed by the pdf_processing queue.

Messages contain only metadata (file_id, file_path, etc.) — never
the actual PDF binary.
"""

import json
import logging
import os

import aio_pika

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# ===========================
# Configuration (from env)
# ===========================
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")
RAG_EXCHANGE = os.getenv("RAG_RABBITMQ_EXCHANGE", "pdf_exchange")
RAG_QUEUE = os.getenv("RAG_RABBITMQ_QUEUE", "pdf_processing")
RAG_ROUTING_KEY = os.getenv("RAG_RABBITMQ_ROUTING_KEY", "pdf.process")

# ===========================
# Lazy connection singleton
# ===========================
_connection: aio_pika.abc.AbstractRobustConnection | None = None
_channel: aio_pika.abc.AbstractChannel | None = None


async def _get_channel() -> aio_pika.abc.AbstractChannel:
    """
    Return a reusable channel, creating the connection lazily.
    Also declares the exchange and queue (idempotent).
    """
    global _connection, _channel

    if _connection is None or _connection.is_closed:
        logger.info("Connecting to RabbitMQ: %s", RABBITMQ_URL)
        _connection = await aio_pika.connect_robust(RABBITMQ_URL)
        _channel = None  # force new channel on new connection

    if _channel is None or _channel.is_closed:
        _channel = await _connection.channel()

        # Declare durable exchange
        exchange = await _channel.declare_exchange(
            RAG_EXCHANGE,
            aio_pika.ExchangeType.DIRECT,
            durable=True,
        )

        # Declare durable queue
        queue = await _channel.declare_queue(RAG_QUEUE, durable=True)

        # Bind queue to exchange with routing key
        await queue.bind(exchange, routing_key=RAG_ROUTING_KEY)

        logger.info(
            "Declared exchange=%s, queue=%s, routing_key=%s",
            RAG_EXCHANGE,
            RAG_QUEUE,
            RAG_ROUTING_KEY,
        )

    return _channel


async def publish_pdf_job(
    file_id: str,
    object_key: str,
    filename: str,
    session_id: str,
) -> None:
    """
    Publish a single PDF processing job to RabbitMQ.

    The message is persistent (delivery_mode=2) so it survives
    RabbitMQ restarts.
    """
    channel = await _get_channel()

    exchange = await channel.get_exchange(RAG_EXCHANGE)

    message_body = {
        "file_id": file_id,
        "object_key": object_key,
        "filename": filename,
        "session_id": session_id,
    }

    message = aio_pika.Message(
        body=json.dumps(message_body).encode(),
        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        content_type="application/json",
    )

    await exchange.publish(message, routing_key=RAG_ROUTING_KEY)
    logger.info("Published PDF job: file_id=%s, filename=%s", file_id, filename)


async def close() -> None:
    """Close the RabbitMQ connection gracefully."""
    global _connection, _channel
    if _connection and not _connection.is_closed:
        await _connection.close()
        logger.info("RabbitMQ connection closed")
    _connection = None
    _channel = None
