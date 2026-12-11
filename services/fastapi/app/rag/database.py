from contextlib import contextmanager
from typing import Any, Iterator
from uuid import UUID

from sqlalchemy import Select, func, select, text
from sqlalchemy.orm import Session

from app.db.base import LocalSession, engine
from app.models import Base, Document, DocumentChunk
from app.rag.text import ParsedChunk


@contextmanager
def get_session() -> Iterator[Session]:
    """Mở một Session: tự commit khi thành công, rollback khi có lỗi."""
    session = LocalSession()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _to_uuid(value: str | UUID) -> UUID:
    return value if isinstance(value, UUID) else UUID(value)


def _document_to_dict(document: Document) -> dict[str, Any]:
    return {column.name: getattr(document, column.name) for column in Document.__table__.columns}


def init_database() -> None:
    # Câu lệnh duy nhất không có tương đương trong ORM nên phải dùng text().
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(bind=engine)


def find_document_by_hash(file_hash: str) -> dict[str, Any] | None:
    with get_session() as session:
        document = session.scalar(select(Document).where(Document.file_hash == file_hash))
        return _document_to_dict(document) if document is not None else None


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
        document = session.get(Document, _to_uuid(document_id))
        if document is not None:
            document.status = "failed"
            document.error_message = message[:2000]


def store_chunks(
    document_id: str,
    chunks: list[ParsedChunk],
    embeddings: list[list[float]],
) -> None:
    if len(chunks) != len(embeddings):
        raise ValueError("Chunk and embedding counts do not match")

    doc_uuid = _to_uuid(document_id)
    with get_session() as session:
        session.add_all(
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

        document = session.get(Document, doc_uuid)
        if document is not None:
            document.status = "ready"
            document.chunk_count = len(chunks)
            document.error_message = None


def list_documents() -> list[dict[str, Any]]:
    with get_session() as session:
        documents = session.scalars(select(Document).order_by(Document.created_at.desc())).all()
        return [
            {
                "id": document.id,
                "filename": document.filename,
                "status": document.status,
                "error_message": document.error_message,
                "chunk_count": document.chunk_count,
                "created_at": document.created_at,
            }
            for document in documents
        ]


def delete_document(document_id: str) -> str | None:
    with get_session() as session:
        document = session.get(Document, _to_uuid(document_id))
        if document is None:
            return None

        storage_path = document.storage_path
        # Các chunk được xoá theo bởi ON DELETE CASCADE ở database (passive_deletes=True).
        session.delete(document)
        return storage_path


def _hybrid_search_statement(query: str, embedding: list[float], limit: int) -> Select[Any]:
    candidate_limit = max(limit * 4, 20)

    ts_query = func.websearch_to_tsquery("simple", query)
    distance = DocumentChunk.embedding.cosine_distance(embedding)
    keyword_match = DocumentChunk.search_vector.bool_op("@@")(ts_query)
    keyword_score = func.ts_rank_cd(DocumentChunk.search_vector, ts_query)

    # Bảng xếp hạng theo ngữ nghĩa (vector).
    semantic = (
        select(
            DocumentChunk.id.label("id"),
            func.row_number().over(order_by=distance).label("rank"),
        )
        .order_by(distance)
        .limit(candidate_limit)
        .cte("semantic")
    )

    # Bảng xếp hạng theo từ khoá (full-text).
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

    return (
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


def hybrid_search(query: str, embedding: list[float], limit: int) -> list[dict[str, Any]]:
    statement = _hybrid_search_statement(query, embedding, limit)
    with get_session() as session:
        return [dict(row) for row in session.execute(statement).mappings().all()]