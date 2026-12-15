from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.db.base import LocalSession, engine
from app.models import Base, Document, DocumentChunk
from app.rag.text import ParsedChunk


@contextmanager
def session_scope() -> Iterator[Session]:
    session = LocalSession()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _parse_uuid(value: str | UUID) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


def _document_to_dict(document: Document) -> dict[str, Any]:
    return {
        "id": document.id,
        "filename": document.filename,
        "content_type": document.content_type,
        "file_hash": document.file_hash,
        "storage_path": document.storage_path,
        "status": document.status,
        "error_message": document.error_message,
        "chunk_count": document.chunk_count,
        "created_at": document.created_at,
    }


def init_database() -> None:
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(bind=conn, checkfirst=True)


def find_document_by_hash(file_hash: str) -> dict[str, Any] | None:
    with session_scope() as session:
        document = session.scalars(
            select(Document).where(Document.file_hash == file_hash)
        ).first()
        return _document_to_dict(document) if document is not None else None


def create_document(
    document_id: str,
    filename: str,
    content_type: str | None,
    file_hash: str,
    storage_path: str,
) -> None:
    with session_scope() as session:
        session.add(
            Document(
                id=_parse_uuid(document_id),
                filename=filename,
                content_type=content_type,
                file_hash=file_hash,
                storage_path=storage_path,
            )
        )


def mark_document_failed(document_id: str, message: str) -> None:
    with session_scope() as session:
        session.execute(
            update(Document)
            .where(Document.id == _parse_uuid(document_id))
            .values(status="failed", error_message=message[:2000])
        )


def store_chunks(
    document_id: str,
    chunks: list[ParsedChunk],
    embeddings: list[list[float]],
) -> None:
    if len(chunks) != len(embeddings):
        raise ValueError("Chunk and embedding counts do not match")

    doc_id = _parse_uuid(document_id)
    chunk_models = [
        DocumentChunk(
            document_id=doc_id,
            chunk_index=index,
            content=chunk.content,
            page_number=chunk.page_number,
            section_title=chunk.section_title,
            metadata_=chunk.metadata,
            embedding=embedding,
        )
        for index, (chunk, embedding) in enumerate(zip(chunks, embeddings, strict=True))
    ]
    with session_scope() as session:
        session.add_all(chunk_models)
        session.execute(
            update(Document)
            .where(Document.id == doc_id)
            .values(status="ready", chunk_count=len(chunks), error_message=None)
        )


def list_documents() -> list[dict[str, Any]]:
    stmt = select(
        Document.id,
        Document.filename,
        Document.status,
        Document.error_message,
        Document.chunk_count,
        Document.created_at,
    ).order_by(Document.created_at.desc())

    with session_scope() as session:
        return [dict(row) for row in session.execute(stmt).mappings()]


def delete_document(document_id: str) -> str | None:
    stmt = (
        delete(Document)
        .where(Document.id == _parse_uuid(document_id))
        .returning(Document.storage_path)
    )
    with session_scope() as session:
        return session.execute(stmt).scalar_one_or_none()


def hybrid_search(query: str, embedding: list[float], limit: int) -> list[dict[str, Any]]:
    candidate_limit = max(limit * 4, 20)
    distance = DocumentChunk.embedding.cosine_distance(embedding)
    ts_query = func.websearch_to_tsquery("simple", query)
    keyword_rank = func.ts_rank_cd(DocumentChunk.search_vector, ts_query)
    keyword_match = DocumentChunk.search_vector.bool_op("@@")(ts_query)

    semantic = (
        select(
            DocumentChunk.id,
            func.row_number().over(order_by=distance).label("rank"),
        )
        .order_by(distance)
        .limit(candidate_limit)
        .cte("semantic")
    )

    keyword = (
        select(
            DocumentChunk.id,
            func.row_number().over(order_by=keyword_rank.desc()).label("rank"),
        )
        .where(keyword_match)
        .order_by(keyword_rank.desc())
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
            keyword_match.label("keyword_match"),
        )
        .select_from(fused)
        .join(DocumentChunk, DocumentChunk.id == fused.c.id)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(Document.status == "ready")
        .order_by(fused.c.score.desc())
        .limit(limit)
    )

    with session_scope() as session:
        return [dict(row) for row in session.execute(stmt).mappings()]
