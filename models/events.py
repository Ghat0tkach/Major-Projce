from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class TwilioMediaPayload(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    payload: str
    track: str | None = None
    chunk: str | None = None
    timestamp: str | None = None


class TwilioStartPayload(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    call_sid: str | None = Field(default=None, alias="callSid")
    stream_sid: str | None = Field(default=None, alias="streamSid")
    account_sid: str | None = Field(default=None, alias="accountSid")
    custom_parameters: dict[str, Any] = Field(default_factory=dict, alias="customParameters")


class TwilioStreamEvent(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    event: Literal["connected", "start", "media", "mark", "stop", "dtmf"]
    sequence_number: str | None = Field(default=None, alias="sequenceNumber")
    stream_sid: str | None = Field(default=None, alias="streamSid")
    start: TwilioStartPayload | None = None
    media: TwilioMediaPayload | None = None
