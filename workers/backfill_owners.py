"""Attach missing owners only where SQL and Qdrant agree on file, session and digest."""

import argparse
from qdrant_client.models import (
    FieldCondition,
    Filter,
    MatchValue,
    IsEmptyCondition,
    PayloadField,
)
from db import SessionLocal
from models.document import Document
from models.session import Session
from storage import vector_client


def backfill(db, client, apply=False):
    count = 0
    rows = db.query(Document, Session.user_id).join(
        Session, Session.id == Document.session_id
    )
    for doc, owner in rows.filter(Document.status == "COMPLETED"):
        if not owner or not doc.file_hash or not doc.session_id:
            continue
        checks = {
            "file_id": doc.id,
            "session_id": doc.session_id,
            "file_hash": doc.file_hash,
        }
        conditions = [
            FieldCondition(key="metadata." + key, match=MatchValue(value=value))
            for key, value in checks.items()
        ]
        conditions.append(
            IsEmptyCondition(is_empty=PayloadField(key="metadata.user_id"))
        )
        selection = Filter(must=conditions)
        missing = client.count("docs", count_filter=selection, exact=True).count
        if missing and apply:
            client.set_payload(
                "docs",
                payload={"user_id": owner, "source": doc.filename},
                key="metadata",
                points=selection,
                wait=True,
            )
        count += missing
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    client = vector_client()
    with SessionLocal() as db:
        print("Matching chunks", backfill(db, client, args.apply))
    client.close()
