import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


class Setting:
    DATABASE_URL: str = os.getenv("DATABASE_URL")

    OPENAI_API_KEY: str | None = os.getenv("OPENAI_API_KEY")
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    OPENAI_EMBEDDING_MODEL: str = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    ORGANIZATION_ID: str | None = os.getenv("ORGANIZATION_ID") or None
    PROJECT_ID: str | None = os.getenv("PROJECT_ID") or None

    MAX_UPLOAD_MB: int = int(os.getenv("MAX_UPLOAD_MB", "20"))
    UPLOAD_DIR: Path = Path(os.getenv("UPLOAD_DIR", "storage/uploads"))
    RAG_TOP_K: int = int(os.getenv("RAG_TOP_K", "5"))
    RAG_MIN_SIMILARITY: float = float(os.getenv("RAG_MIN_SIMILARITY", "0.3"))

    @property
    def embedding_dimensions(self) -> int:
        return int(os.getenv("EMBEDDING_DIMENSIONS", "1536"))

    # Lowercase names used by the RAG modules (app/rag).
    @property
    def database_url(self) -> str:
        # psycopg.connect() does not accept SQLAlchemy's "+psycopg" driver suffix.
        return self.DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1)

    @property
    def max_upload_mb(self) -> int:
        return self.MAX_UPLOAD_MB

    @property
    def upload_dir(self) -> Path:
        self.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        return self.UPLOAD_DIR


settings = Setting()


@lru_cache
def get_settings() -> Setting:
    return settings
