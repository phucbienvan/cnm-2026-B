from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any, Iterator
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID as PG_UUID
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship
from sqlalchemy.schema import CreateIndex

from app.core.config import get_settings
from app.rag.text import ParsedChunk


class Base(DeclarativeBase):
    pass


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    filename: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str | None] = mapped_column(Text)
    file_hash: Mapped[str] = mapped_column(Text, unique=True)
    storage_path: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="processing")
    error_message: Mapped[str | None] = mapped_column(Text)
    chunk_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    chunks: Mapped[list[DocumentChunk]] = relationship(
        back_populates="document", passive_deletes="all"
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index"),
        Index("chunks_document_id_idx", "document_id"),
        Index("chunks_search_vector_idx", "search_vector", postgresql_using="gin"),
        Index(
            "chunks_embedding_hnsw_idx",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE")
    )
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    page_number: Mapped[int | None] = mapped_column(Integer)
    section_title: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, server_default=text("'{}'::jsonb")
    )
    embedding: Mapped[list[float]] = mapped_column(
        Vector(get_settings().embedding_dimensions)
    )
    search_vector: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('simple', coalesce(section_title, '') || ' ' || content)",
            persisted=True,
        ),
    )

    document: Mapped[Document] = relationship(back_populates="chunks")


@lru_cache(maxsize=1)
def _get_engine() -> Engine:
    url = make_url(get_settings().database_url).set(drivername="postgresql+psycopg")
    return create_engine(url)


@contextmanager
def connection() -> Iterator[Session]:
    with Session(_get_engine()) as session, session.begin():
        yield session


def init_database() -> None:
    with connection() as session:
        session.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn = session.connection()
        Base.metadata.create_all(conn)

        # Existing tables may still be missing indexes.
        for index in DocumentChunk.__table__.indexes:
            conn.execute(CreateIndex(index, if_not_exists=True))


def find_document_by_hash(file_hash: str) -> dict[str, Any] | None:
    statement = select(Document.__table__).where(Document.file_hash == file_hash)
    with connection() as session:
        row = session.execute(statement).mappings().first()
        return dict(row) if row is not None else None


def create_document(
    document_id: str,
    filename: str,
    content_type: str | None,
    file_hash: str,
    storage_path: str,
) -> None:
    with connection() as session:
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
    statement = (
        update(Document)
        .where(Document.id == UUID(document_id))
        .values(status="failed", error_message=message[:2000])
    )
    with connection() as session:
        session.execute(statement)


def store_chunks(
    document_id: str,
    chunks: list[ParsedChunk],
    embeddings: list[list[float]],
) -> None:
    if len(chunks) != len(embeddings):
        raise ValueError("Chunk and embedding counts do not match")

    document_uuid = UUID(document_id)
    rows = [
        DocumentChunk(
            document_id=document_uuid,
            chunk_index=index,
            content=chunk.content,
            page_number=chunk.page_number,
            section_title=chunk.section_title,
            metadata_=chunk.metadata,
            embedding=embedding,
        )
        for index, (chunk, embedding) in enumerate(zip(chunks, embeddings, strict=True))
    ]
    with connection() as session:
        session.add_all(rows)
        session.flush()
        session.execute(
            update(Document)
            .where(Document.id == document_uuid)
            .values(status="ready", chunk_count=len(chunks), error_message=None)
        )


def list_documents() -> list[dict[str, Any]]:
    statement = select(
        Document.id,
        Document.filename,
        Document.status,
        Document.error_message,
        Document.chunk_count,
        Document.created_at,
    ).order_by(Document.created_at.desc())
    with connection() as session:
        return [dict(row) for row in session.execute(statement).mappings()]


def delete_document(document_id: str) -> str | None:
    statement = (
        delete(Document)
        .where(Document.id == UUID(document_id))
        .returning(Document.storage_path)
    )
    with connection() as session:
        return session.execute(statement).scalar_one_or_none()


def hybrid_search(query: str, embedding: list[float], limit: int) -> list[dict[str, Any]]:
    candidate_limit = max(limit * 4, 20)
    distance = DocumentChunk.embedding.cosine_distance(embedding)
    tsquery = func.websearch_to_tsquery("simple", query)
    keyword_match = DocumentChunk.search_vector.bool_op("@@")(tsquery)
    keyword_order = func.ts_rank_cd(DocumentChunk.search_vector, tsquery).desc()

    semantic = (
        select(DocumentChunk.id, func.row_number().over(order_by=distance).label("rank"))
        .order_by(distance)
        .limit(candidate_limit)
        .cte("semantic")
    )
    keyword = (
        select(
            DocumentChunk.id,
            func.row_number().over(order_by=keyword_order).label("rank"),
        )
        .where(keyword_match)
        .order_by(keyword_order)
        .limit(candidate_limit)
        .cte("keyword")
    )
    score = func.coalesce(Decimal("1.0") / (60 + semantic.c.rank), 0) + func.coalesce(
        Decimal("1.0") / (60 + keyword.c.rank), 0
    )
    fused = (
        select(
            func.coalesce(semantic.c.id, keyword.c.id).label("id"),
            score.label("score"),
        )
        .select_from(semantic.join(keyword, semantic.c.id == keyword.c.id, full=True))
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
    with connection() as session:
        return [dict(row) for row in session.execute(statement).mappings()]
