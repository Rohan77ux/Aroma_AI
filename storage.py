import os
from dotenv import load_dotenv
from qdrant_client import QdrantClient

load_dotenv()


def vector_client():
    if os.getenv("AROMA_ENV") == "production" and (
        not os.getenv("QDRANT_URL", "").startswith("https://") or not os.getenv("QDRANT_API_KEY")
    ):
        raise RuntimeError("Production requires HTTPS and authentication for Qdrant")
    return QdrantClient(
        url=os.getenv("QDRANT_URL", "http://localhost:6333"),
        api_key=os.getenv("QDRANT_API_KEY") or None,
        check_compatibility=False,
    )
