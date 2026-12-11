from typing import Any
from uuid import UUID

from sqlalchemy import func, literal, select, text, update

from app.db.base import LocalSession, engine
from app.models import Base, Document, DocumentChunk
from app.rag.text import ParsedChunk


def init_database() -> None:
    with engine.begin() as connection:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(bind=engine)


def find_document_by_hash(file_hash: str) -> dict[str, Any] | None:
    with LocalSession() as db:
        document = db.scalar(
            select(Document).where(Document.file_hash == file_hash)
        )
        if document is None:
            return None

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


def create_document(
    document_id: str,
    filename: str,
    content_type: str | None,
    file_hash: str,
    storage_path: str,
) -> None:
    with LocalSession.begin() as db:
        db.add(
            Document(
                id=UUID(document_id),
                filename=filename,
                content_type=content_type,
                file_hash=file_hash,
                storage_path=storage_path,
            )
        )


def mark_document_failed(document_id: str, message: str) -> None:
    with LocalSession.begin() as db:
        db.execute(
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

    document_uuid = UUID(document_id)
    with LocalSession.begin() as db:
        db.add_all(
            [
                DocumentChunk(
                    document_id=document_uuid,
                    chunk_index=index,
                    content=chunk.content,
                    page_number=chunk.page_number,
                    section_title=chunk.section_title,
                    metadata_=chunk.metadata,
                    embedding=embedding,
                )
                for index, (chunk, embedding) in enumerate(
                    zip(chunks, embeddings, strict=True)
                )
            ]
        )
        db.execute(
            update(Document)
            .where(Document.id == document_uuid)
            .values(status="ready", chunk_count=len(chunks), error_message=None)
        )


def list_documents() -> list[dict[str, Any]]:
    with LocalSession() as db:
        rows = db.execute(
            select(
                Document.id,
                Document.filename,
                Document.status,
                Document.error_message,
                Document.chunk_count,
                Document.created_at,
            ).order_by(Document.created_at.desc())
        )
        return [dict(row) for row in rows.mappings()]


def delete_document(document_id: str) -> str | None:
    with LocalSession.begin() as db:
        document = db.get(Document, UUID(document_id))
        if document is None:
            return None

        storage_path = document.storage_path
        db.delete(document)
        return storage_path


def hybrid_search(
    query: str, embedding: list[float], limit: int
) -> list[dict[str, Any]]:
    candidate_limit = max(limit * 4, 20)
    query_vector = DocumentChunk.embedding.cosine_distance(embedding)
    query_ts = func.websearch_to_tsquery("simple", query)

    semantic = (
        select(
            DocumentChunk.id.label("id"),
            func.row_number().over(order_by=query_vector).label("rank"),
        )
        .order_by(query_vector)
        .limit(candidate_limit)
        .cte("semantic")
    )

    keyword_rank = func.ts_rank_cd(DocumentChunk.search_vector, query_ts)
    keyword = (
        select(
            DocumentChunk.id.label("id"),
            func.row_number().over(order_by=keyword_rank.desc()).label("rank"),
        )
        .where(DocumentChunk.search_vector.op("@@")(query_ts))
        .order_by(keyword_rank.desc())
        .limit(candidate_limit)
        .cte("keyword")
    )

    fused = (
        select(
            func.coalesce(semantic.c.id, keyword.c.id).label("id"),
            (
                func.coalesce(literal(1.0) / (60 + semantic.c.rank), literal(0.0))
                + func.coalesce(literal(1.0) / (60 + keyword.c.rank), literal(0.0))
            ).label("score"),
        )
        .select_from(
            semantic.join(keyword, semantic.c.id == keyword.c.id, full=True)
        )
        .cte("fused")
    )

    statement = (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            DocumentChunk.content,
            DocumentChunk.page_number,
            DocumentChunk.section_title,
            Document.filename,
            fused.c.score,
            (literal(1.0) - query_vector).label("semantic_similarity"),
            DocumentChunk.search_vector.op("@@")(query_ts).label("keyword_match"),
        )
        .select_from(
            fused.join(DocumentChunk, DocumentChunk.id == fused.c.id).join(
                Document, Document.id == DocumentChunk.document_id
            )
        )
        .where(Document.status == "ready")
        .order_by(fused.c.score.desc())
        .limit(limit)
    )

    with LocalSession() as db:
        rows = db.execute(statement)
        return [dict(row) for row in rows.mappings()]
