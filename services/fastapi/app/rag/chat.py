from typing import Any

from app.core.config import get_settings
from app.rag.database import hybrid_search
from app.rag.openai_service import embed_query, generate_answer
from app.rag.text import build_context, build_single_source_context, is_relevant_result

NO_ANSWER = "Không tìm thấy thông tin liên quan trong tài liệu."


def answer_question(
    question: str,
    top_k: int | None = None,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    limit = top_k or settings.RAG_TOP_K

    results = hybrid_search(question, embed_query(question), limit)
    relevant = [r for r in results if is_relevant_result(r, settings.RAG_MIN_SIMILARITY)]
    if not relevant:
        return {"answer": NO_ANSWER, "sources": []}

    if len({r["document_id"] for r in relevant}) == 1:
        context = build_single_source_context(relevant)
    else:
        context = build_context(relevant)

    return {
        "answer": generate_answer(question, context, history),
        "sources": [
            {
                "document_id": str(r["document_id"]),
                "filename": r["filename"],
                "page_number": r["page_number"],
                "section_title": r["section_title"],
                "score": float(r["score"]),
                "semantic_similarity": float(r["semantic_similarity"]),
                "keyword_match": bool(r["keyword_match"]),
            }
            for r in relevant
        ],
    }
