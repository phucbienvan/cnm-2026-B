import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Computed,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    create_engine,
    delete,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    sessionmaker,
)

from app.core.config import get_settings
from app.rag.text import ParsedChunk

class Base(DeclarativeBase):
    pass


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str | None] = mapped_column(Text)
    file_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="processing")
    error_message: Mapped[str | None] = mapped_column(Text)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer)
    section_title: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False)
    embedding = mapped_column(Vector(get_settings().embedding_dimensions), nullable=False)
    search_vector = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('simple', coalesce(section_title, '') || ' ' || content)",
            persisted=True,
        ),
    )
def _database_url() -> str:
    url = get_settings().database_url
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


engine = create_engine(_database_url(), pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def get_session() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _to_dict(obj: Any) -> dict[str, Any]:
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns}

def init_database() -> None:
    dimensions = get_settings().embedding_dimensions
    with get_session() as session:
        session.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        session.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id uuid PRIMARY KEY,
                    filename text NOT NULL,
                    content_type text,
                    file_hash text NOT NULL UNIQUE,
                    storage_path text NOT NULL,
                    status text NOT NULL DEFAULT 'processing',
                    error_message text,
                    chunk_count integer NOT NULL DEFAULT 0,
                    created_at timestamptz NOT NULL DEFAULT now()
                )
                """
            )
        )
        session.execute(
            text(
                f"""
                CREATE TABLE IF NOT EXISTS document_chunks (
                    id bigserial PRIMARY KEY,
                    document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_index integer NOT NULL,
                    content text NOT NULL,
                    page_number integer,
                    section_title text,
                    metadata jsonb NOT NULL DEFAULT '{{}}'::jsonb,
                    embedding vector({dimensions}) NOT NULL,
                    search_vector tsvector GENERATED ALWAYS AS (
                        to_tsvector('simple', coalesce(section_title, '') || ' ' || content)
                    ) STORED,
                    UNIQUE(document_id, chunk_index)
                )
                """
            )
        )
        session.execute(
            text("CREATE INDEX IF NOT EXISTS chunks_document_id_idx ON document_chunks(document_id)")
        )
        session.execute(
            text(
                "CREATE INDEX IF NOT EXISTS chunks_search_vector_idx "
                "ON document_chunks USING gin(search_vector)"
            )
        )
        session.execute(
            text(
                "CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw_idx "
                "ON document_chunks USING hnsw (embedding vector_cosine_ops)"
            )
        )

def find_document_by_hash(file_hash: str) -> dict[str, Any] | None:
    with get_session() as session:
        doc = session.scalar(select(Document).where(Document.file_hash == file_hash))
        return _to_dict(doc) if doc else None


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
                id=uuid.UUID(str(document_id)),
                filename=filename,
                content_type=content_type,
                file_hash=file_hash,
                storage_path=storage_path,
            )
        )


def mark_document_failed(document_id: str, message: str) -> None:
    with get_session() as session:
        session.execute(
            update(Document)
            .where(Document.id == uuid.UUID(str(document_id)))
            .values(status="failed", error_message=message[:2000])
        )


def store_chunks(
    document_id: str,
    chunks: list[ParsedChunk],
    embeddings: list[list[float]],
) -> None:
    if len(chunks) != len(embeddings):
        raise ValueError("Chunk and embedding counts do not match")

    doc_uuid = uuid.UUID(str(document_id))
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
        session.flush()
        session.execute(
            update(Document)
            .where(Document.id == doc_uuid)
            .values(status="ready", chunk_count=len(chunks), error_message=None)
        )


def list_documents() -> list[dict[str, Any]]:
    with get_session() as session:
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
        return [dict(r) for r in rows]


def delete_document(document_id: str) -> str | None:
    with get_session() as session:
        return session.scalar(
            delete(Document)
            .where(Document.id == uuid.UUID(str(document_id)))
            .returning(Document.storage_path)
        )


def hybrid_search(query: str, embedding: list[float], limit: int) -> list[dict[str, Any]]:
    candidate_limit = max(limit * 4, 20)

    ts_query = func.websearch_to_tsquery("simple", query)
    distance = DocumentChunk.embedding.cosine_distance(embedding)
    keyword_score = func.ts_rank_cd(DocumentChunk.search_vector, ts_query)
    keyword_match = DocumentChunk.search_vector.op("@@")(ts_query)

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

    fused = (
        select(
            func.coalesce(semantic.c.id, keyword.c.id).label("id"),
            (
                func.coalesce(1.0 / (60 + semantic.c.rank), 0.0)
                + func.coalesce(1.0 / (60 + keyword.c.rank), 0.0)
            ).label("score"),
        )
        .select_from(semantic.join(keyword, semantic.c.id == keyword.c.id, full=True))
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

    with get_session() as session:
        return [dict(r) for r in session.execute(stmt).mappings()]