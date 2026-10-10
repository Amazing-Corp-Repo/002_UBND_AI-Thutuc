from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: UUID
    text: str = Field(min_length=1, max_length=4000)
    conversation_id: UUID | None = None
    reply_to: int | None = Field(default=None, gt=0)
    procedure_id: str | None = Field(default=None, min_length=1, max_length=128)


class ChatResponse(BaseModel):
    request_id: UUID
    conversation_id: UUID
    message_id: int
    kind: str
    answer: str
    blocks: list[dict[str, Any]]
    clarify: dict[str, Any] | None
    engine: Literal["rules", "ollama", "approved_excerpts"]
    catalog_revision: int | None = None
