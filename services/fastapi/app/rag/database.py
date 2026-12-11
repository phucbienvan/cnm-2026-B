from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, literal_column, select, text, update
from sqlalchemy.orm import Session

from app.db.base import LocalSession, engine
from app.models import Base, Document, DocumentChunk
from app.rag.text import ParsedChunk


@contextmanager
def session_scope() -> Iterator[Session]:
    # begin() commits on success and rolls back on exception.
    with LocalSession() as session, session.begin():
        yield session


def init_database() -> None:
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)


def find_document_by_hash(file_hash: str) -> dict[str, Any] | None:
    with session_scope() as session:
        document = session.scalars(
            select(Document).where(Document.file_hash == file_hash)
        ).first()
        if document is None:
            return None
        return {column.key: getattr(document, column.key) for column in Document.__table__.columns}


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
                id=UUID(document_id),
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
            .where(Document.id == UUID(document_id))
            .values(status="failed", error_message=message[:2000])
        )


def store_chunks(
    document_id: str,
    chunks: list[ParsedChunk],
    embeddings: list[list[float]],
) -> None:
    if len(chunks) != len(embeddings):
        raise ValueError("Chunk and embedding counts do not match")

    doc_id = UUID(document_id)
    with session_scope() as session:
        session.add_all(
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
        )
        session.execute(
            update(Document)
            .where(Document.id == doc_id)
            .values(status="ready", chunk_count=len(chunks), error_message=None)
        )


def list_documents() -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.execute(
            select(
                Document.id,
                Document.filename,
                Document.status,
                Document.error_message,
                Document.chunk_count,
                Document.created_at,
            ).order_by(Document.created_at.desc())
        ).mappings()
        return [dict(row) for row in rows]


def delete_document(document_id: str) -> str | None:
    with session_scope() as session:
        # Chunks are removed by the database's ON DELETE CASCADE.
        return session.execute(
            delete(Document)
            .where(Document.id == UUID(document_id))
            .returning(Document.storage_path)
        ).scalar_one_or_none()


def hybrid_search(query: str, embedding: list[float], limit: int) -> list[dict[str, Any]]:
    candidate_limit = max(limit * 4, 20)
    distance = DocumentChunk.embedding.cosine_distance(embedding)
    tsquery = func.websearch_to_tsquery(literal_column("'simple'::regconfig"), query)
    matches = DocumentChunk.search_vector.op("@@", is_comparison=True)(tsquery)
    keyword_rank = func.ts_rank_cd(DocumentChunk.search_vector, tsquery).desc()

    semantic = (
        select(DocumentChunk.id, func.row_number().over(order_by=distance).label("rank"))
        .order_by(distance)
        .limit(candidate_limit)
        .cte("semantic")
    )
    keyword = (
        select(DocumentChunk.id, func.row_number().over(order_by=keyword_rank).label("rank"))
        .where(matches)
        .order_by(keyword_rank)
        .limit(candidate_limit)
        .cte("keyword")
    )
    # Reciprocal rank fusion with k = 60.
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
            matches.label("keyword_match"),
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
