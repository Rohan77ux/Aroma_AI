"""Document model — tracks uploaded files and their processing status."""

from enum import Enum as PyEnum
from sqlalchemy import Column, String, Integer, Text, TIMESTAMP
from sqlalchemy.sql import func

from db import Base


class DocumentStatus(str, PyEnum):
    UPLOADED = "UPLOADED"
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Document(Base):
    __tablename__ = "documents"

    id = Column(String, primary_key=True)              # file_id (UUID)
    filename = Column(String, nullable=False)
    file_path = Column(String, nullable=False)
    file_hash = Column(String, index=True)
    session_id = Column(String, index=True)
    status = Column(String, default=DocumentStatus.UPLOADED)
    error_message = Column(Text, nullable=True)
    chunk_count = Column(Integer, nullable=True)         # stored after processing
    created_at = Column(TIMESTAMP, server_default=func.now())
    updated_at = Column(TIMESTAMP, server_default=func.now(), onupdate=func.now())


from sqlalchemy import Index
_pending = Document.status.in_(["UPLOADED", "QUEUED", "PROCESSING"])
Index("uq_upload_pending", Document.session_id, Document.file_hash, unique=True,
      sqlite_where=_pending, postgresql_where=_pending)
