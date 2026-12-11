from contextlib import contextmanager
from typing import Any, Iterator
from uuid import UUID

from sqlalchemy import Boolean, delete, func, select, text, update
from sqlalchemy.orm import Session

from app.db.base import LocalSession, engine
from app.models import Base, Document, DocumentChunk
from app.rag.text import ParsedChunk


@contextmanager
def get_session() -> Iterator[Session]:
    """Mở một Session, tự commit khi thành công và rollback khi có lỗi."""
    db = LocalSession()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_database() -> None:
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(bind=engine)


def _document_to_dict(doc: Document) -> dict[str, Any]:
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


def find_document_by_hash(file_hash: str) -> dict[str, Any] | None:
    with get_session() as db:
        doc = db.scalar(select(Document).where(Document.file_hash == file_hash))
        return _document_to_dict(doc) if doc else None


def create_document(
    document_id: str,
    filename: str,
    content_type: str | None,
    file_hash: str,
    storage_path: str,
) -> None:
    with get_session() as db:
        db.add(
            Document(
                id=UUID(str(document_id)),
                filename=filename,
                content_type=content_type,
                file_hash=file_hash,
                storage_path=storage_path,
            )
        )


def mark_document_failed(document_id: str, message: str) -> None:
    with get_session() as db:
        db.execute(
            update(Document)
            .where(Document.id == UUID(str(document_id)))
            .values(status="failed", error_message=message[:2000])
        )


def store_chunks(
    document_id: str,
    chunks: list[ParsedChunk],
    embeddings: list[list[float]],
) -> None:
    if len(chunks) != len(embeddings):
        raise ValueError("Chunk and embedding counts do not match")

    doc_uuid = UUID(str(document_id))
    with get_session() as db:
        db.add_all(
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
        )
        db.flush()
        db.execute(
            update(Document)
            .where(Document.id == doc_uuid)
            .values(status="ready", chunk_count=len(chunks), error_message=None)
        )


def list_documents() -> list[dict[str, Any]]:
    with get_session() as db:
        rows = db.execute(
            select(
                Document.id,
                Document.filename,
                Document.status,
                Document.error_message,
                Document.chunk_count,
                Document.created_at,
            ).order_by(Document.created_at.desc())
        ).all()
        return [dict(row._mapping) for row in rows]


def delete_document(document_id: str) -> str | None:
    with get_session() as db:
        return db.scalar(
            delete(Document)
            .where(Document.id == UUID(str(document_id)))
            .returning(Document.storage_path)
        )


def hybrid_search(query: str, embedding: list[float], limit: int) -> list[dict[str, Any]]:
    candidate_limit = max(limit * 4, 20)
    ts_query = func.websearch_to_tsquery("simple", query)
    distance = DocumentChunk.embedding.cosine_distance(embedding)
    keyword_match = DocumentChunk.search_vector.op("@@", return_type=Boolean)(ts_query)
    keyword_score = func.ts_rank_cd(DocumentChunk.search_vector, ts_query)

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
            func.row_number().over(order_by=keyword_score.desc()).label("rank"),
        )
        .where(keyword_match)
        .order_by(keyword_score.desc())
        .limit(candidate_limit)
        .cte("keyword")
    )

    # Gộp hai bảng xếp hạng bằng Reciprocal Rank Fusion.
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
            keyword_match.label("keyword_match"),
        )
        .select_from(fused)
        .join(DocumentChunk, DocumentChunk.id == fused.c.id)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(Document.status == "ready")
        .order_by(fused.c.score.desc())
        .limit(limit)
    )

    with get_session() as db:
        return [dict(row._mapping) for row in db.execute(stmt).all()]