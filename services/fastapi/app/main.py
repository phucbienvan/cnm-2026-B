from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from app.routes.user import router as user_router
from app.routes.document import router as document_router
from app.routes.chat import router as chat_router
from app.routes.web import router as web_router
from app.db.base import LocalSession
from sqlalchemy import text


app = FastAPI(title="CNM FastAPI")
app.include_router(user_router)
app.include_router(document_router)
app.include_router(chat_router)
app.include_router(web_router)
app.mount(
    "/static",
    StaticFiles(directory=Path(__file__).resolve().parent / "web" / "static"),
    name="static",
)

@app.get("/health")
def health() -> dict[str, str]:
    with LocalSession() as session:
        session.execute(text("SELECT 1"))

    return {
        "message" : "database connected"
    }
