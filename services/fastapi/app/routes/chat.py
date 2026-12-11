from fastapi import APIRouter
from typing import Literal

from pydantic import BaseModel, Field

from app.rag.chat import answer_question

router = APIRouter(prefix="/chat", tags=["Chat"])


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    top_k: int | None = Field(default=None, ge=1, le=20)
    history: list[ChatMessage] = Field(default_factory=list, max_length=20)


class ChatSource(BaseModel):
    document_id: str
    filename: str
    page_number: int | None
    section_title: str | None
    score: float
    semantic_similarity: float
    keyword_match: bool


class ChatResponse(BaseModel):
    answer: str
    sources: list[ChatSource]


@router.post("", response_model=ChatResponse)
def chat(payload: ChatRequest) -> dict:
    return answer_question(
        payload.question.strip(),
        payload.top_k,
        [message.model_dump() for message in payload.history],
    )
