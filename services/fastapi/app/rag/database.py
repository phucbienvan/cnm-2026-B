from contextlib import contextmanager
from typing import Any, Iterator
from uuid import UUID

from sqlalchemy import create_engine, func, literal, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models import Base, Document, DocumentChunk
from app.rag.text import ParsedChunk


def _engine():
    url = get_settings().DATABASE_URL
    if url.startswith('postgresql://'):
        url = url.replace('postgresql://', 'postgresql+psycopg://', 1)
    return create_engine(url)


# Construct the engine lazily so importing this module does not require a database URL.
_engine_instance = None


def get_engine():
    global _engine_instance
    if _engine_instance is None:
        _engine_instance = _engine()
    return _engine_instance


@contextmanager
def session() -> Iterator[Session]:
    with sessionmaker(bind=get_engine(), expire_on_commit=False)() as db:
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise


def init_database() -> None:
    engine = get_engine()
    # PostgreSQL extensions are database objects rather than ORM entities.
    with engine.begin() as conn:
        conn.execute(text('CREATE EXTENSION IF NOT EXISTS vector'))
        Base.metadata.create_all(conn)


def find_document_by_hash(file_hash: str) -> dict[str, Any] | None:
    with session() as db:
        document = db.scalar(select(Document).where(Document.file_hash == file_hash))
        if document is None:
            return None
        return {column.name: getattr(document, column.key) for column in Document.__table__.columns}


def create_document(
    document_id: str,
    filename: str,
    content_type: str | None,
    file_hash: str,
    storage_path: str,
) -> None:
    with session() as db:
        db.add(Document(id=UUID(document_id), filename=filename, content_type=content_type,
                        file_hash=file_hash, storage_path=storage_path))


def mark_document_failed(document_id: str, message: str) -> None:
    with session() as db:
        document = db.get(Document, UUID(document_id))
        if document is not None:
            document.status = 'failed'
            document.error_message = message[:2000]


def store_chunks(
    document_id: str,
    chunks: list[ParsedChunk],
    embeddings: list[list[float]],
) -> None:
    if len(chunks) != len(embeddings):
        raise ValueError('Chunk and embedding counts do not match')

    with session() as db:
        db.add_all([
            DocumentChunk(
                document_id=UUID(document_id), chunk_index=index, content=chunk.content,
                page_number=chunk.page_number, section_title=chunk.section_title,
                metadata_=chunk.metadata, embedding=embedding,
            )
            for index, (chunk, embedding) in enumerate(zip(chunks, embeddings, strict=True))
        ])
        document = db.get(Document, UUID(document_id))
        if document is not None:
            document.status = 'ready'
            document.chunk_count = len(chunks)
            document.error_message = None


def list_documents() -> list[dict[str, Any]]:
    with session() as db:
        rows = db.execute(
            select(Document.id, Document.filename, Document.status, Document.error_message,
                   Document.chunk_count, Document.created_at).order_by(Document.created_at.desc())
        ).mappings().all()
        return [dict(row) for row in rows]


def delete_document(document_id: str) -> str | None:
    with session() as db:
        document = db.get(Document, UUID(document_id))
        if document is None:
            return None
        storage_path = document.storage_path
        db.delete(document)
        return storage_path


def hybrid_search(query: str, embedding: list[float], limit: int) -> list[dict[str, Any]]:
    candidate_limit = max(limit * 4, 20)
    distance = DocumentChunk.embedding.cosine_distance(embedding)
    search_query = func.websearch_to_tsquery('simple', query)
    matches = DocumentChunk.search_vector.bool_op('@@')(search_query)
    keyword_rank = func.ts_rank_cd(DocumentChunk.search_vector, search_query)

    semantic = (
        select(DocumentChunk.id.label('id'),
               func.row_number().over(order_by=distance).label('rank'))
        .order_by(distance).limit(candidate_limit).cte('semantic')
    )
    keyword = (
        select(DocumentChunk.id.label('id'),
               func.row_number().over(order_by=keyword_rank.desc()).label('rank'))
        .where(matches).order_by(keyword_rank.desc()).limit(candidate_limit).cte('keyword')
    )
    fused = (
        select(
            func.coalesce(semantic.c.id, keyword.c.id).label('id'),
            (func.coalesce(literal(1.0) / (60 + semantic.c.rank), 0.0)
             + func.coalesce(literal(1.0) / (60 + keyword.c.rank), 0.0)).label('score'),
        )
        .select_from(semantic.join(keyword, semantic.c.id == keyword.c.id, full=True))
        .cte('fused')
    )
    statement = (
        select(DocumentChunk.id, DocumentChunk.document_id, DocumentChunk.content,
               DocumentChunk.page_number, DocumentChunk.section_title, Document.filename,
               fused.c.score, (1 - distance).label('semantic_similarity'),
               matches.label('keyword_match'))
        .select_from(DocumentChunk)
        .join(fused, DocumentChunk.id == fused.c.id)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(Document.status == 'ready')
        .order_by(fused.c.score.desc()).limit(limit)
    )
    with session() as db:
        return [dict(row) for row in db.execute(statement).mappings().all()]
