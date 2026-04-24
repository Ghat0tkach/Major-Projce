import asyncio
import base64
import logging
from dataclasses import dataclass
from typing import Literal

from config import settings
from services.audio import AudioFrame


logger = logging.getLogger("uvicorn.error")


SttQueueItemType = Literal["audio", "flush"]


@dataclass(slots=True)
class SttQueueItem:
    type: SttQueueItemType
    frame: AudioFrame | None = None


class SttAudioQueue:
    def __init__(self, maxsize: int = 512) -> None:
        self._queue: asyncio.Queue[SttQueueItem | None] = asyncio.Queue(maxsize=maxsize)
        self._closed = False

    async def put_audio(self, frame: AudioFrame) -> None:
        if self._closed:
            return
        await self._queue.put(SttQueueItem(type="audio", frame=frame))

    async def flush(self) -> None:
        if self._closed:
            return
        await self._queue.put(SttQueueItem(type="flush"))

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._queue.put(None)

    def __aiter__(self) -> "SttAudioQueue":
        return self

    async def __anext__(self) -> SttQueueItem:
        item = await self._queue.get()
        if item is None:
            raise StopAsyncIteration
        return item


@dataclass(slots=True)
class SttTranscript:
    text: str
    request_id: str | None
    language_code: str | None
    language_probability: float | None
    audio_duration: float | None
    processing_latency: float | None


async def sarvam_stt_loop(
    stt_queue: SttAudioQueue,
    transcript_queue: asyncio.Queue[str] | None = None,
) -> None:
    if not settings.sarvam_api_key:
        logger.warning("SARVAM_API_KEY is missing; STT loop is disabled")
        async for _ in stt_queue:
            pass
        return

    try:
        from sarvamai import AsyncSarvamAI
    except ImportError:
        logger.warning("sarvamai package is not installed; STT loop is disabled")
        async for _ in stt_queue:
            pass
        return

    client = AsyncSarvamAI(api_subscription_key=settings.sarvam_api_key)

    try:
        async with client.speech_to_text_streaming.connect(
            language_code=settings.sarvam_language,
            model=settings.sarvam_stt_model,
            mode=settings.sarvam_stt_mode,
            sample_rate=str(settings.sarvam_stt_sample_rate),
            input_audio_codec=settings.sarvam_stt_input_audio_codec,
            high_vad_sensitivity=bool_param(settings.sarvam_stt_high_vad_sensitivity),
            vad_signals=bool_param(settings.sarvam_stt_vad_signals),
            flush_signal=bool_param(settings.sarvam_stt_flush_signal),
        ) as ws:
            logger.info(
                "Sarvam STT connected model=%s mode=%s language=%s sample_rate=%s codec=%s",
                settings.sarvam_stt_model,
                settings.sarvam_stt_mode,
                settings.sarvam_language,
                settings.sarvam_stt_sample_rate,
                settings.sarvam_stt_input_audio_codec,
            )

            sender = asyncio.create_task(send_audio_to_sarvam(ws, stt_queue))
            receiver = asyncio.create_task(receive_sarvam_transcripts(ws, transcript_queue))
            done, pending = await asyncio.wait(
                {sender, receiver},
                return_when=asyncio.FIRST_EXCEPTION,
            )

            for task in done:
                task.result()

            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    except Exception:
        logger.exception("Sarvam STT stream failed")
        async for _ in stt_queue:
            pass


async def send_audio_to_sarvam(ws: object, stt_queue: SttAudioQueue) -> None:
    frame_count = 0

    async for item in stt_queue:
        if item.type == "flush":
            await ws.flush()
            logger.info("Sarvam STT flush sent")
            continue

        if item.frame is None:
            continue

        frame_count += 1
        audio_b64 = base64.b64encode(item.frame.pcm_16k).decode("ascii")
        await ws.transcribe(
            audio=audio_b64,
            encoding=settings.sarvam_stt_message_encoding,
            sample_rate=settings.sarvam_stt_sample_rate,
        )

        if settings.vad_log_every_n_frames > 0 and frame_count % settings.vad_log_every_n_frames == 0:
            logger.info(
                "Sarvam STT audio sent frames=%s sequence=%s bytes=%s",
                frame_count,
                item.frame.sequence_number,
                len(item.frame.pcm_16k),
            )


async def receive_sarvam_transcripts(
    ws: object,
    transcript_queue: asyncio.Queue[str] | None = None,
) -> None:
    async for response in ws:
        response_type = getattr(response, "type", None)
        data = getattr(response, "data", None)

        if response_type == "data":
            transcript = extract_transcript(data)
            if transcript and transcript.text:
                logger.info(
                    "Sarvam transcript text=%r language=%s latency=%.3f audio_duration=%.3f",
                    transcript.text,
                    transcript.language_code,
                    transcript.processing_latency or 0.0,
                    transcript.audio_duration or 0.0,
                )
                if transcript_queue is not None:
                    await transcript_queue.put(transcript.text)
            continue

        if response_type == "events":
            logger.info(
                "Sarvam STT event type=%s signal=%s",
                getattr(data, "event_type", None),
                getattr(data, "signal_type", None),
            )
            continue

        if response_type == "error":
            logger.error(
                "Sarvam STT error code=%s message=%s",
                getattr(data, "code", None),
                getattr(data, "error", None),
            )
            continue

        logger.info("Sarvam STT response type=%s data=%s", response_type, data)


def extract_transcript(data: object) -> SttTranscript | None:
    if data is None:
        return None

    metrics = getattr(data, "metrics", None)
    return SttTranscript(
        text=getattr(data, "transcript", "") or "",
        request_id=getattr(data, "request_id", None),
        language_code=getattr(data, "language_code", None),
        language_probability=getattr(data, "language_probability", None),
        audio_duration=getattr(metrics, "audio_duration", None),
        processing_latency=getattr(metrics, "processing_latency", None),
    )


def bool_param(value: bool) -> str:
    return "true" if value else "false"
