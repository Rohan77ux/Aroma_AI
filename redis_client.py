import os
import redis
import json
from dotenv import load_dotenv

load_dotenv()
if os.getenv("AROMA_ENV") == "production" and not os.getenv("REDIS_URL", "").startswith("rediss://"):
    raise RuntimeError("Use a TLS Redis endpoint in production")
redis_client = redis.Redis.from_url(
    os.getenv("REDIS_URL", "redis://localhost:6379"),
    decode_responses=True,
    socket_timeout=3,
    socket_connect_timeout=3,
)

import logging

logger = logging.getLogger("redis_client")


def get_chat_summary(session_id: str) -> str:
    """Retrieve the detailed conversation summary for this session from Redis."""
    try:
        key = f"chat_summary:{session_id}"
        data = redis_client.get(key)
        return str(data) if data else ""
    except Exception:
        logger.warning("Redis get_chat_summary unavailable")
        return ""


def save_chat_summary(session_id: str, summary: str, expires_in: int = 86400):
    """Save the detailed conversation summary to Redis with a 24-hour default TTL."""
    try:
        key = f"chat_summary:{session_id}"
        redis_client.set(
            key,
            summary,
            ex=expires_in,  # ⏳ expires in 24 hours
        )
    except Exception:
        logger.warning("Redis save_chat_summary unavailable")


def clear_chat_summary(session_id: str):
    """Delete the chat summary from Redis."""
    try:
        redis_client.delete(f"chat_summary:{session_id}")
    except Exception:
        logger.warning("Redis clear_chat_summary unavailable")


# Backward-compatible chat history helpers
def get_chat_history(session_id: str):
    try:
        key = f"chat:{session_id}"
        data = redis_client.get(key)
        if data:
            try:
                return json.loads(data)
            except Exception:
                return []
    except Exception:
        logger.warning("Redis get_chat_history unavailable")
    return []


def save_chat_history(session_id: str, messages: list):
    try:
        key = f"chat:{session_id}"
        redis_client.set(key, json.dumps(messages), ex=3600)
    except Exception:
        logger.warning("Redis save_chat_history unavailable")


def clear_chat(session_id: str):
    try:
        redis_client.delete(f"chat:{session_id}")
        redis_client.delete(f"chat_summary:{session_id}")
    except Exception:
        logger.warning("Redis clear_chat unavailable")


# ===========================
#  CROSS-SESSION USER MEMORY
#  Key: memory:{user_id}
#  Value: JSON list of keyword phrases
#  Expires 30 days after the last write
# ===========================
MEMORY_CAP = 50


def get_user_memory(user_id: str) -> list[str]:
    """Retrieve the user's cross-session memory keywords."""
    key = f"memory:{user_id}"
    data = redis_client.get(key)
    if data and redis_client.ttl(key) == -1:
        redis_client.expire(key, 2592000)
    return json.loads(data) if data else []


def memory_version(user_id):
    return int(redis_client.get(f"memory-version:{user_id}") or 0)


def save_user_memory(user_id, memories, version):
    # Never restore an old snapshot after a concurrent clear.
    redis_client.eval(
        """
        if tonumber(redis.call('get', KEYS[1]) or '0') == tonumber(ARGV[1]) then
            redis.call('set', KEYS[2], ARGV[2], 'EX', 2592000)
        end
    """,
        2,
        f"memory-version:{user_id}",
        f"memory:{user_id}",
        version,
        json.dumps(memories[-MEMORY_CAP:]),
    )


def clear_user_memory(user_id):
    redis_client.pipeline().incr(f"memory-version:{user_id}").delete(
        f"memory:{user_id}"
    ).execute()


def is_token_blacklisted(jti):
    return bool(redis_client.exists(f"blacklist:{jti}"))
