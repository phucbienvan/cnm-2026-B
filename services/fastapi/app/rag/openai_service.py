from collections.abc import Iterable
from functools import lru_cache

from openai import OpenAI

from app.core.config import get_settings

EMBEDDING_BATCH_SIZE = 100

SYSTEM_PROMPT = (
    "Bạn là trợ lý trả lời câu hỏi dựa trên tài liệu. "
    "Chỉ sử dụng thông tin trong phần ngữ cảnh được cung cấp. "
    "Nếu ngữ cảnh không đủ để trả lời, hãy nói rõ là không tìm thấy thông tin trong tài liệu. "
    "Trích dẫn nguồn theo dạng [Nguồn N] sau mỗi ý."
)


@lru_cache
def get_client() -> OpenAI:
    settings = get_settings()
    return OpenAI(
        api_key=settings.OPENAI_API_KEY,
        organization=settings.ORGANIZATION_ID,
        project=settings.PROJECT_ID,
    )


def embed_texts(texts: Iterable[str]) -> list[list[float]]:
    settings = get_settings()
    items = list(texts)
    embeddings: list[list[float]] = []
    for start in range(0, len(items), EMBEDDING_BATCH_SIZE):
        response = get_client().embeddings.create(
            model=settings.OPENAI_EMBEDDING_MODEL,
            input=items[start : start + EMBEDDING_BATCH_SIZE],
            dimensions=settings.embedding_dimensions,
        )
        embeddings.extend(item.embedding for item in sorted(response.data, key=lambda d: d.index))
    return embeddings


def embed_query(text: str) -> list[float]:
    return embed_texts([text])[0]


def generate_answer(
    question: str,
    context: str,
    history: list[dict[str, str]] | None = None,
) -> str:
    response = get_client().chat.completions.create(
        model=get_settings().OPENAI_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            *({"role": m["role"], "content": m["content"]} for m in history or []),
            {"role": "user", "content": f"Ngữ cảnh:\n{context}\n\nCâu hỏi: {question}"},
        ],
    )
    return response.choices[0].message.content or ""
