import os

from sqlalchemy import URL, create_engine
from sqlalchemy.orm import sessionmaker
from app.core.config import settings

database_url = settings.DATABASE_URL or URL.create(
    "mysql+pymysql",
    username=os.getenv("DB_USERNAME"),
    password=os.getenv("DB_PASSWORD"),
    host=os.getenv("DB_HOST", "localhost"),
    database=os.getenv("DB_DATABASE"),
)
engine = create_engine(database_url, pool_pre_ping=True)
LocalSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

def get_db():
    db = LocalSession()
    try:
        yield db
    finally:
        db.close()
