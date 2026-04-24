import asyncio
import base64
import binascii
import time
from dataclasses import dataclass

try:
    import audioop
except ImportError as exc:  # pragma: no cover - depends on Python version
    raise RuntimeError(
        "audioop is required for Twilio mu-law conversion. "
        "Install audioop-lts on Python 3.13+."
    ) from exc

from models.events import TwilioStreamEvent


TWILIO_SAMPLE_RATE = 8_000
VAD_SAMPLE_RATE = 16_000
SAMPLE_WIDTH_BYTES = 2
CHANNELS = 1


@dataclass(slots=True)
class AudioConversionState:
    ratecv_state: object | None = None


@dataclass(slots=True)
class AudioFrame:
    sequence_number: str | None
    stream_sid: str | None
    chunk: str | None
    timestamp_ms: int | None
    ulaw_bytes: bytes
    pcm_8k: bytes
    pcm_16k: bytes
    received_at: float

    @property
    def duration_ms(self) -> float:
        sample_count = len(self.pcm_16k) / SAMPLE_WIDTH_BYTES
        return (sample_count / VAD_SAMPLE_RATE) * 1000


class AudioBuffer:
    def __init__(self, maxsize: int = 256) -> None:
        self._queue: asyncio.Queue[AudioFrame | None] = asyncio.Queue(maxsize=maxsize)
        self._closed = False

    async def put(self, frame: AudioFrame) -> None:
        if self._closed:
            return
        await self._queue.put(frame)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._queue.put(None)

    def __aiter__(self) -> "AudioBuffer":
        return self

    async def __anext__(self) -> AudioFrame:
        frame = await self._queue.get()
        if frame is None:
            raise StopAsyncIteration
        return frame


def decode_twilio_payload(payload: str) -> bytes:
    try:
        return base64.b64decode(payload, validate=True)
    except binascii.Error as exc:
        raise ValueError("Invalid base64 media payload from Twilio") from exc


def ulaw_to_pcm_8k(ulaw_bytes: bytes) -> bytes:
    return audioop.ulaw2lin(ulaw_bytes, SAMPLE_WIDTH_BYTES)


def pcm_8k_to_pcm_16k(pcm_8k: bytes, state: AudioConversionState) -> bytes:
    pcm_16k, state.ratecv_state = audioop.ratecv(
        pcm_8k,
        SAMPLE_WIDTH_BYTES,
        CHANNELS,
        TWILIO_SAMPLE_RATE,
        VAD_SAMPLE_RATE,
        state.ratecv_state,
    )
    return pcm_16k


def media_event_to_audio_frame(
    event: TwilioStreamEvent,
    conversion_state: AudioConversionState,
) -> AudioFrame:
    if event.media is None:
        raise ValueError("Twilio event does not contain a media payload")

    ulaw_bytes = decode_twilio_payload(event.media.payload)
    pcm_8k = ulaw_to_pcm_8k(ulaw_bytes)
    pcm_16k = pcm_8k_to_pcm_16k(pcm_8k, conversion_state)

    timestamp_ms: int | None
    try:
        timestamp_ms = int(event.media.timestamp) if event.media.timestamp is not None else None
    except ValueError:
        timestamp_ms = None

    return AudioFrame(
        sequence_number=event.sequence_number,
        stream_sid=event.stream_sid,
        chunk=event.media.chunk,
        timestamp_ms=timestamp_ms,
        ulaw_bytes=ulaw_bytes,
        pcm_8k=pcm_8k,
        pcm_16k=pcm_16k,
        received_at=time.monotonic(),
    )


def pcm_rms(pcm_16k: bytes) -> int:
    if not pcm_16k:
        return 0
    return audioop.rms(pcm_16k, SAMPLE_WIDTH_BYTES)
