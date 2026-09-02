import redis
import json

# Connect to Redis (Docker running on localhost:6379)
redis_client = redis.Redis(
    host="localhost",
    port=6379,
    decode_responses=True
)


def get_chat_history(session_id: str):
    key = f"chat:{session_id}"
    data = redis_client.get(key)

    if data:
        return json.loads(data)
    return []


def save_chat_history(session_id: str, messages: list):
    key = f"chat:{session_id}"

    redis_client.set(
        key,
        json.dumps(messages),
        ex=3600  # ⏳ expires in 1 hour
    )


def clear_chat(session_id: str):
    redis_client.delete(f"chat:{session_id}")


# ===========================
#  CROSS-SESSION USER MEMORY
#  Key: memory:{user_id}
#  Value: JSON list of keyword phrases
#  No TTL — persists indefinitely
# ===========================
MEMORY_CAP = 50


def get_user_memory(user_id: str) -> list[str]:
    """Retrieve the user's cross-session memory keywords."""
    key = f"memory:{user_id}"
    data = redis_client.get(key)

    if data:
        return json.loads(data)
    return []


def save_user_memory(user_id: str, memories: list[str]):
    """Save user memory keywords (capped at MEMORY_CAP, newest last)."""
    key = f"memory:{user_id}"
    # Keep only the most recent entries
    capped = memories[-MEMORY_CAP:]

    redis_client.set(
        key,
        json.dumps(capped),
    )


def clear_user_memory(user_id: str):
    """Delete all cross-session memory for a user."""
    redis_client.delete(f"memory:{user_id}")