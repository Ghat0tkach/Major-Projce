from typing import Any, Literal

from pydantic import BaseModel, Field


AgentType = Literal["reception", "billing", "urgent"]
LanguageType = Literal["english", "hindi", "hinglish"]
BookingStage = Literal["idle", "collecting_details", "offer_pending", "awaiting_payment", "confirmed"]
BookingToolName = Literal[
    "check_availability",
    "payment_link_or_resend",
    "check_payment_status",
    "exit_booking",
    "none",
]


class AgentDecision(BaseModel):
    agent: AgentType = "reception"
    reason: str = ""
    language: LanguageType = "hinglish"
    should_use_rag: bool = False
    summary: str = ""


class BookingExtraction(BaseModel):
    date_iso: str | None = None
    preferred_slot: str | None = None
    confidence: float = 0.0
    missing_fields: list[str] = Field(default_factory=list)
    notes: str = ""


class BookingToolDecision(BaseModel):
    tool: BookingToolName = "none"
    reason: str = ""
    confidence: float = 0.0
    should_exit: bool = False


class ConversationTurn(BaseModel):
    role: Literal["user", "assistant"] = Field(...)
    text: str = Field(...)


class SessionState(BaseModel):
    call_sid: str | None = None
    stream_sid: str | None = None
    caller_phone: str | None = None
    language: LanguageType = "hinglish"
    active_agent: AgentType = "reception"
    last_user_text: str = ""
    booking_stage: BookingStage = "idle"
    booking_date: str | None = None
    booking_slot: str | None = None
    booking_id: str | None = None
    payment_link_id: str | None = None
    payment_link_url: str | None = None
    payment_status: str = "none"
    booking_trace: dict[str, Any] | None = None
    turns: list[ConversationTurn] = Field(default_factory=list)
