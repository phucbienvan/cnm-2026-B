"""Create documents and document chunks."""

from alembic import op

revision = "1c0d839f75b2"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE documents (
            id CHAR(36) PRIMARY KEY,
            filename VARCHAR(255) NOT NULL,
            content_type VARCHAR(100),
            file_hash VARCHAR(255) NOT NULL UNIQUE,
            storage_path TEXT NOT NULL,
            status VARCHAR(50) NOT NULL DEFAULT 'processing',
            error_message TEXT,
            chunk_count INT NOT NULL DEFAULT 0,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    op.execute("""
        CREATE TABLE document_chunks (
            id BIGINT AUTO_INCREMENT PRIMARY KEY,
            document_id CHAR(36) NOT NULL,
            chunk_index INT NOT NULL,
            content LONGTEXT NOT NULL,
            page_number INT,
            section_title VARCHAR(255),
            metadata JSON NOT NULL,
            embedding JSON NOT NULL,
            UNIQUE KEY uq_document_chunk (document_id, chunk_index),
            KEY chunks_document_id_idx (document_id),
            FULLTEXT KEY chunks_search_idx (section_title, content),
            CONSTRAINT fk_chunks_document
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
        )
    """)


def downgrade() -> None:
    op.drop_table("document_chunks")
    op.drop_table("documents")