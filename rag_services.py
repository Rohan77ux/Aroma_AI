"""
RAG Services — reusable PDF processing pipeline.

Extracted from main.py so both the FastAPI upload endpoint and the
RabbitMQ worker can call the exact same processing logic without
code duplication.

Pipeline:  PDF → extract text → chunk → embed → store in Qdrant
"""

import os
import hashlib
import logging
from dotenv import load_dotenv

load_dotenv()

import pymupdf as fitz
from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
import uuid
import docx2txt
from pathlib import Path
from storage import vector_client
from langchain_qdrant import QdrantVectorStore

logger = logging.getLogger(__name__)

# ===========================
# Constants
# ===========================
GAP_THRESHOLD_PT = 1.5
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 100
EMBEDDING_MODEL = "text-embedding-3-small"
QDRANT_COLLECTION = "docs"


# ===========================
# File hash
# ===========================
def calculate_file_hash(file_path: str) -> str:
    """
    Calculate SHA-256 hash of a file.
    Used to detect duplicate uploads.
    """
    sha256 = hashlib.sha256()

    with open(file_path, "rb") as f:
        while chunk := f.read(8192):
            sha256.update(chunk)

    return sha256.hexdigest()


def calculate_bytes_hash(data: bytes) -> str:
    """
    Calculate SHA-256 hash of raw bytes.
    Used when the file is in memory (uploaded to MinIO without touching disk).
    """
    return hashlib.sha256(data).hexdigest()


# ===========================
# PDF text extraction
# ===========================
def _reconstruct_line(spans: list[tuple[float, float, str]]) -> str:
    """
    spans: list of (x0, x1, text) for one visual line, sorted by x0.
    Inserts a space wherever the horizontal gap between spans exceeds
    GAP_THRESHOLD_PT — purely based on geometry, no word lists, no
    domain knowledge. Works identically for names, URLs, code, numbers,
    or anything else.
    """
    if not spans:
        return ""
    out = spans[0][2]
    prev_x1 = spans[0][1]
    for x0, x1, text in spans[1:]:
        gap = x0 - prev_x1
        if (
            gap > GAP_THRESHOLD_PT
            and not out.endswith(" ")
            and not text.startswith(" ")
        ):
            out += " "
        out += text
        prev_x1 = x1
    return out


def extract_pdf_text_layout_aware(file_path: str) -> list[Document]:
    """
    Extract text from a PDF using span-level layout data so visually
    separate text (different columns, icon-prefixed rows, adjacent
    links with no embedded space) gets a space between it, even when
    the PDF itself never included a space character there. Returns one
    LangChain Document per page.
    """
    docs = []
    pdf = fitz.open(file_path)

    if len(pdf) > 300 or pdf.needs_pass:
        pdf.close()
        raise ValueError("Unsupported PDF")
    size = 0
    for page_num, page in enumerate(pdf):
        raw = page.get_text(
            "dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
        )
        lines_text = []

        for block in raw.get("blocks", []):
            for line in block.get("lines", []):
                spans = []
                for span in line.get("spans", []):
                    text = span.get("text", "")
                    if not text:
                        continue
                    x0, y0, x1, y1 = span["bbox"]
                    spans.append((x0, x1, text))
                spans.sort(key=lambda s: s[0])  # left to right
                if spans:
                    lines_text.append(_reconstruct_line(spans))

        page_text = "\n".join(lines_text)
        size += len(page_text)
        if size > 1_000_000:
            pdf.close()
            raise ValueError("Too much text")
        docs.append(
            Document(
                page_content=page_text,
                metadata={"source": file_path, "page": page_num},
            )
        )

    pdf.close()
    return docs


def load_document(file_location: str, ext: str):
    """Load a document with the best available extraction for its type."""
    if ext == ".pdf":
        return extract_pdf_text_layout_aware(file_location)
    elif ext == ".txt":
        return [
            Document(page_content=Path(file_location).read_text(encoding="utf-8-sig"))
        ]
    elif ext == ".docx":
        return [Document(page_content=docx2txt.process(file_location))]
    else:
        return None


# ===========================
# Duplicate check
# ===========================
def process_document(
    file_path: str,
    file_id: str,
    session_id: str,
    file_hash: str,
    user_id: str,
    filename: str,
) -> int:
    """
    Run the full RAG ingestion pipeline for a single document:
      1. Load/extract text
      2. Chunk with RecursiveCharacterTextSplitter
      3. Attach metadata (file_id, session_id, file_hash)
      4. Generate embeddings via OpenAI
      5. Store vectors in Qdrant

    Returns the number of chunks stored.
    Raises on failure (caller is responsible for status updates).
    """
    ext = os.path.splitext(file_path)[1].lower()

    # 1. Load document
    logger.info("Loading document: %s (ext=%s)", file_path, ext)
    docs = load_document(file_path, ext)

    if docs is None:
        raise ValueError(f"Unsupported file type: {ext}")

    if not docs:
        raise ValueError(f"No content extracted from: {file_path}")

    if sum(len(doc.page_content) for doc in docs) > 1_000_000:
        raise ValueError("Too much text")

    # 2. Chunk
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
    )
    chunks = splitter.split_documents(docs)
    logger.info("Split into %d chunks", len(chunks))

    # 3. Attach metadata
    if not chunks or len(chunks) > 1500:
        raise ValueError("No usable text or document too large")
    for chunk in chunks:
        chunk.metadata.update(user_id=user_id, source=filename)
        chunk.metadata["file_id"] = file_id
        chunk.metadata["session_id"] = session_id
        chunk.metadata["file_hash"] = file_hash

    # 4 & 5. Embed and store in Qdrant
    embeddings = OpenAIEmbeddings(model=EMBEDDING_MODEL)

    client = vector_client()
    vectorstore = QdrantVectorStore(
        client=client,
        collection_name=QDRANT_COLLECTION,
        embedding=embeddings,
    )

    ids = [
        str(uuid.uuid5(uuid.NAMESPACE_URL, f"aroma:{file_id}:{i}"))
        for i in range(len(chunks))
    ]
    try:
        vectorstore.add_documents(chunks, ids=ids)
    finally:
        client.close()
    logger.info("Stored %d chunks in Qdrant for file_id=%s", len(chunks), file_id)

    return len(chunks)
