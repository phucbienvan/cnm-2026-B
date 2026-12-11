import uuid
from contextlib import contextmanager
from typing import Any, Iterator

from sqlalchemy import delete, func, select, text, update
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


def find_document_by_hash(file_hash: str) -> Document | None:
    with LocalSession() as session:
        stmt = select(Document).where(Document.file_hash == file_hash)
        return session.scalar(stmt)


def create_document(
    document_id: str | uuid.UUID,
    filename: str,
    content_type: str | None,
    file_hash: str,
    storage_path: str,
) -> Document:
    with get_session() as session:
        document = Document(
            id=_to_uuid(document_id),
            filename=filename,
            content_type=content_type,
            file_hash=file_hash,
            storage_path=storage_path,
        )
        session.add(document)
        session.flush()
        return document


def mark_document_failed(document_id: str | uuid.UUID, message: str) -> None:
    with get_session() as session:
        stmt = (
            update(Document)
            .where(Document.id == _to_uuid(document_id))
            .values(status="failed", error_message=message[:2000])
        )
        session.execute(stmt)


def store_chunks(
    document_id: str | uuid.UUID,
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
        if chunk_models:
            session.add_all(chunk_models)
        stmt = (
            update(Document)
            .where(Document.id == doc_uuid)
            .values(status="ready", chunk_count=len(chunks), error_message=None)
        )
        session.execute(stmt)


def list_documents() -> list[Document]:
    with LocalSession() as session:
        stmt = select(Document).order_by(Document.created_at.desc())
        return list(session.scalars(stmt).all())


def delete_document(document_id: str | uuid.UUID) -> str | None:
    with get_session() as session:
        stmt = (
            delete(Document)
            .where(Document.id == _to_uuid(document_id))
            .returning(Document.storage_path)
        )
        return session.scalar(stmt)


def hybrid_search(query: str, embedding: list[float], limit: int) -> list[dict[str, Any]]:
    candidate_limit = max(limit * 4, 20)
    semantic_distance = DocumentChunk.embedding.cosine_distance(embedding)
    ts_query = func.websearch_to_tsquery("simple", query)
    ts_rank = func.ts_rank_cd(DocumentChunk.search_vector, ts_query)
    keyword_match_expr = DocumentChunk.search_vector.op("@@")(ts_query)

    semantic_cte = (
        select(
            DocumentChunk.id.label("id"),
            func.row_number().over(order_by=semantic_distance).label("rank"),
        )
        .order_by(semantic_distance)
        .limit(candidate_limit)
        .cte("semantic")
    )

    keyword_cte = (
        select(
            DocumentChunk.id.label("id"),
            func.row_number().over(order_by=ts_rank.desc()).label("rank"),
        )
        .where(keyword_match_expr)
        .order_by(ts_rank.desc())
        .limit(candidate_limit)
        .cte("keyword")
    )

    fused_cte = (
        select(
            func.coalesce(semantic_cte.c.id, keyword_cte.c.id).label("id"),
            (
                func.coalesce(1.0 / (60 + semantic_cte.c.rank), 0.0)
                + func.coalesce(1.0 / (60 + keyword_cte.c.rank), 0.0)
            ).label("score"),
        )
        .select_from(
            semantic_cte.outerjoin(
                keyword_cte, semantic_cte.c.id == keyword_cte.c.id, full=True
            )
        )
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
            fused_cte.c.score,
            (1 - semantic_distance).label("semantic_similarity"),
            keyword_match_expr.label("keyword_match"),
        )
        .select_from(fused_cte)
        .join(DocumentChunk, DocumentChunk.id == fused_cte.c.id)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(Document.status == "ready")
        .order_by(fused_cte.c.score.desc())
        .limit(limit)
    )

    with LocalSession() as session:
        rows = session.execute(stmt).mappings().all()
        return [dict(row) for row in rows]
