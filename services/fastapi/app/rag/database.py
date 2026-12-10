from contextlib import contextmanager
from typing import Any, Iterator
import uuid

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db.base import LocalSession, engine
from app.models import Base, Document, DocumentChunk
from app.rag.text import ParsedChunk


@contextmanager
def get_session() -> Iterator[Session]:
    session = LocalSession()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _to_uuid(document_id: str | uuid.UUID) -> uuid.UUID:
    return document_id if isinstance(document_id, uuid.UUID) else uuid.UUID(str(document_id))


def init_database() -> None:
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(bind=engine)


def find_document_by_hash(file_hash: str) -> dict[str, Any] | None:
    with get_session() as session:
        doc = session.scalar(select(Document).where(Document.file_hash == file_hash))
        if doc is None:
            return None
        return {
            "id": doc.id,
            "filename": doc.filename,
            "content_type": doc.content_type,
            "file_hash": doc.file_hash,
            "storage_path": doc.storage_path,
            "status": doc.status,
            "error_message": doc.error_message,
            "chunk_count": doc.chunk_count,
            "created_at": doc.created_at,
        }


def create_document(
    document_id: str,
    filename: str,
    content_type: str | None,
    file_hash: str,
    storage_path: str,
) -> None:
    with get_session() as session:
        session.add(
            Document(
                id=_to_uuid(document_id),
                filename=filename,
                content_type=content_type,
                file_hash=file_hash,
                storage_path=storage_path,
            )
        )


def mark_document_failed(document_id: str, message: str) -> None:
    with get_session() as session:
        doc = session.get(Document, _to_uuid(document_id))
        if doc is not None:
            doc.status = "failed"
            doc.error_message = message[:2000]


def store_chunks(
    document_id: str,
    chunks: list[ParsedChunk],
    embeddings: list[list[float]],
) -> None:
    if len(chunks) != len(embeddings):
        raise ValueError("Chunk and embedding counts do not match")

    doc_uuid = _to_uuid(document_id)
    chunk_models = [
        DocumentChunk(
            document_id=doc_uuid,
            chunk_index=index,
            content=chunk.content,
            page_number=chunk.page_number,
            section_title=chunk.section_title,
            metadata_=chunk.metadata,
            embedding=embedding,
        )
        for index, (chunk, embedding) in enumerate(zip(chunks, embeddings, strict=True))
    ]

    with get_session() as session:
        session.add_all(chunk_models)
        doc = session.get(Document, doc_uuid)
        if doc is not None:
            doc.status = "ready"
            doc.chunk_count = len(chunks)
            doc.error_message = None


def list_documents() -> list[dict[str, Any]]:
    with get_session() as session:
        docs = session.scalars(select(Document).order_by(Document.created_at.desc())).all()
        return [
            {
                "id": doc.id,
                "filename": doc.filename,
                "status": doc.status,
                "error_message": doc.error_message,
                "chunk_count": doc.chunk_count,
                "created_at": doc.created_at,
            }
            for doc in docs
        ]


def delete_document(document_id: str) -> str | None:
    with get_session() as session:
        doc = session.get(Document, _to_uuid(document_id))
        if doc is None:
            return None
        storage_path = doc.storage_path
        session.delete(doc)
        return storage_path


def hybrid_search(query: str, embedding: list[float], limit: int) -> list[dict[str, Any]]:
    candidate_limit = max(limit * 4, 20)
    distance = DocumentChunk.embedding.cosine_distance(embedding)
    ts_query = func.websearch_to_tsquery("simple", query)
    ts_rank = func.ts_rank_cd(DocumentChunk.search_vector, ts_query)

    semantic = (
        select(
            DocumentChunk.id.label("id"),
            func.row_number().over(order_by=distance).label("rank"),
        )
        .order_by(distance)
        .limit(candidate_limit)
        .cte("semantic")
    )

    keyword = (
        select(
            DocumentChunk.id.label("id"),
            func.row_number().over(order_by=ts_rank.desc()).label("rank"),
        )
        .where(DocumentChunk.search_vector.op("@@")(ts_query))
        .order_by(ts_rank.desc())
        .limit(candidate_limit)
        .cte("keyword")
    )

    fused = (
        select(
            func.coalesce(semantic.c.id, keyword.c.id).label("id"),
            (
                func.coalesce(1.0 / (60 + semantic.c.rank), 0.0)
                + func.coalesce(1.0 / (60 + keyword.c.rank), 0.0)
            ).label("score"),
        )
        .select_from(semantic.outerjoin(keyword, semantic.c.id == keyword.c.id, full=True))
        .cte("fused")
    )

    stmt = (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            DocumentChunk.content,
            DocumentChunk.page_number,
            DocumentChunk.section_title,
            Document.filename,
            fused.c.score,
            (1 - distance).label("semantic_similarity"),
            DocumentChunk.search_vector.op("@@")(ts_query).label("keyword_match"),
        )
        .select_from(fused)
        .join(DocumentChunk, DocumentChunk.id == fused.c.id)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(Document.status == "ready")
        .order_by(fused.c.score.desc())
        .limit(limit)
    )

    with get_session() as session:
        return [dict(row) for row in session.execute(stmt).mappings().all()]
