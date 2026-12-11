from fastapi import APIRouter, File, HTTPException, UploadFile, status

from app.rag.ingestion import ingest_upload

router = APIRouter(prefix="/documents", tags=["Document"])


# Sync handler: FastAPI runs it in a threadpool, so the slow Docling/OpenAI work
# does not block the event loop.
@router.post("", status_code=status.HTTP_201_CREATED)
def create_document(file: UploadFile = File(...)) -> dict:
    if not file.filename:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Thiếu tên tệp")

    try:
        document_id, chunk_count = ingest_upload(
            file.filename, file.content_type, file.file.read()
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    return {"document_id": document_id, "chunk_count": chunk_count}
