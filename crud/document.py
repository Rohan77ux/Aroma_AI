"""CRUD operations for the Document model (RAG file tracking)."""

from sqlalchemy.orm import Session
from models.document import Document, DocumentStatus


def create_document(
    db: Session,
    file_id: str,
    filename: str,
    file_path: str,
    file_hash: str,
    session_id: str,
) -> Document:
    """Create a new document record with UPLOADED status."""
    doc = Document(
        id=file_id,
        filename=filename,
        file_path=file_path,
        file_hash=file_hash,
        session_id=session_id,
        status=DocumentStatus.UPLOADED,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def update_document_status(
    db: Session,
    file_id: str,
    status: DocumentStatus,
    error_message: str | None = None,
    chunk_count: int | None = None,
) -> Document | None:
    """Update a document's processing status."""
    doc = db.query(Document).filter(Document.id == file_id).first()
    if not doc:
        return None

    doc.status = status
    if error_message is not None:
        doc.error_message = error_message
    if chunk_count is not None:
        doc.chunk_count = chunk_count

    db.commit()
    db.refresh(doc)
    return doc


def get_document(db: Session, file_id: str) -> Document | None:
    """Get a single document by file_id."""
    return db.query(Document).filter(Document.id == file_id).first()


def get_documents_by_session(db: Session, session_id: str) -> list[Document]:
    """Get all documents for a session."""
    return (
        db.query(Document)
        .filter(Document.session_id == session_id)
        .order_by(Document.created_at)
        .all()
    )
