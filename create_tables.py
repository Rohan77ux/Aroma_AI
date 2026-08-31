from db import Base, engine
from models import session, message, document
from mcp_client.models import MCPServer  # noqa: F401 — registers table with Base

if __name__ == "__main__":
    print("Creating tables...")
    Base.metadata.create_all(bind=engine)
    print("Done ✅")