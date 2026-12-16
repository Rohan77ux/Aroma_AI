"""Run document parsing in a disposable process with a bounded lifetime."""

import sys
from db import SessionLocal
from models.document import Document
from models.session import Session
from rag_services import calculate_file_hash, process_document


def index(file_id, path):
    with SessionLocal() as db:
        doc = db.get(Document, file_id)
        owner = db.get(Session, doc.session_id).user_id
        if not owner or calculate_file_hash(path) != doc.file_hash:
            raise ValueError("Unverified input")
        args = (path, doc.id, doc.session_id, doc.file_hash, owner, doc.filename)
    return process_document(*args)


if __name__ == "__main__":
    print(index(*sys.argv[1:]))
