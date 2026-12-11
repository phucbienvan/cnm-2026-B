from html import escape
from pathlib import Path
from string import Template
from typing import Any

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import HTMLResponse

from app.core.config import get_settings
from app.rag.chat import answer_question
from app.rag.database import list_documents
from app.rag.ingestion import ingest_upload

router = APIRouter(prefix="/ui", tags=["Web UI"], include_in_schema=False)

TEMPLATE = Template(
    (Path(__file__).resolve().parent.parent / "web" / "templates" / "index.html").read_text(
        encoding="utf-8"
    )
)
MAX_HISTORY = 20


def _history(roles: list[str], contents: list[str]) -> list[dict[str, str]]:
    history = [
        {"role": role, "content": content}
        for role, content in zip(roles, contents)
        if role in ("user", "assistant") and content.strip()
    ]
    return history[-MAX_HISTORY:]


def _render_history_inputs(history: list[dict[str, str]]) -> str:
    return "\n".join(
        f'<input type="hidden" name="role" value="{escape(m["role"])}">'
        f'<input type="hidden" name="content" value="{escape(m["content"])}">'
        for m in history
    )


def _render_messages(history: list[dict[str, str]], sources: list[dict[str, Any]]) -> str:
    if not history:
        return (
            '<div class="welcome"><h3>Bắt đầu cuộc trò chuyện</h3>'
            "<p>Tải tài liệu lên ở bên trái, sau đó đặt câu hỏi bên dưới.</p></div>"
        )

    parts = [
        f'<div class="message message-{m["role"]}">{escape(m["content"])}</div>'
        for m in history
    ]
    if sources:
        items = []
        for source in sources:
            location = escape(source["filename"])
            if source.get("page_number") is not None:
                location += f", trang {source['page_number']}"
            if source.get("section_title"):
                location += f", mục {escape(source['section_title'])}"
            items.append(
                f"<li>{location} "
                f'<span class="source-score">(độ tương đồng '
                f'{source["semantic_similarity"]:.2f})</span></li>'
            )
        parts.append(
            f'<details class="sources"><summary>Nguồn tham khảo ({len(sources)})</summary>'
            f"<ol>{''.join(items)}</ol></details>"
        )
    return "\n".join(parts)


def _render_documents() -> tuple[str, int]:
    try:
        documents = list_documents()
    except Exception:
        return '<li class="empty">Không tải được danh sách tài liệu.</li>', 0

    if not documents:
        return '<li class="empty">Chưa có tài liệu nào.</li>', 0

    items = []
    for doc in documents:
        status = escape(str(doc["status"]))
        error = (
            f'<p class="doc-error">{escape(doc["error_message"])}</p>'
            if doc.get("error_message")
            else ""
        )
        created = doc["created_at"].strftime("%d/%m/%Y %H:%M") if doc.get("created_at") else ""
        items.append(
            '<li class="doc-item">'
            f'<span class="doc-name">{escape(doc["filename"])}</span>'
            f'<span class="doc-meta"><span class="badge badge-{status}">{status}</span>'
            f'{doc["chunk_count"]} chunks · {created}</span>'
            f"{error}</li>"
        )
    return "\n".join(items), len(documents)


def _render_page(
    history: list[dict[str, str]] | None = None,
    sources: list[dict[str, Any]] | None = None,
    flash: tuple[str, str] | None = None,
    top_k: int | None = None,
) -> HTMLResponse:
    history = history or []
    documents, document_count = _render_documents()
    flash_html = (
        f'<div class="flash flash-{flash[0]}">{escape(flash[1])}</div>' if flash else ""
    )
    html = TEMPLATE.safe_substitute(
        history_inputs=_render_history_inputs(history),
        messages=_render_messages(history, sources or []),
        documents=documents,
        document_count=document_count,
        flash=flash_html,
        top_k=top_k or get_settings().RAG_TOP_K,
    )
    return HTMLResponse(html)


@router.get("", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return _render_page()


@router.post("/chat", response_class=HTMLResponse)
def chat(
    question: str = Form(...),
    top_k: int | None = Form(default=None, ge=1, le=20),
    role: list[str] = Form(default=[]),
    content: list[str] = Form(default=[]),
) -> HTMLResponse:
    history = _history(role, content)
    question = question.strip()[:4000]
    if not question:
        return _render_page(history, flash=("error", "Vui lòng nhập câu hỏi."), top_k=top_k)

    try:
        result = answer_question(question, top_k, history)
    except Exception as exc:
        return _render_page(history, flash=("error", f"Lỗi khi trả lời: {exc}"), top_k=top_k)

    history = [
        *history,
        {"role": "user", "content": question},
        {"role": "assistant", "content": result["answer"]},
    ][-MAX_HISTORY:]
    return _render_page(history, result["sources"], top_k=top_k)


@router.post("/documents", response_class=HTMLResponse)
def upload_document(
    file: UploadFile = File(...),
    role: list[str] = Form(default=[]),
    content: list[str] = Form(default=[]),
) -> HTMLResponse:
    history = _history(role, content)
    if not file.filename:
        return _render_page(history, flash=("error", "Thiếu tên tệp."))

    try:
        document_id, chunk_count = ingest_upload(
            file.filename, file.content_type, file.file.read()
        )
    except Exception as exc:
        return _render_page(history, flash=("error", f"Tải lên thất bại: {exc}"))

    return _render_page(
        history,
        flash=("success", f"Đã xử lý “{file.filename}”: {chunk_count} chunks."),
    )
