import asyncio
import base64
import json
import logging
import shutil
from dataclasses import dataclass
from contextlib import suppress
from typing import Callable, Literal

from fastapi import WebSocket

from config import settings


logger = logging.getLogger("uvicorn.error")


@dataclass(slots=True)
class TtsRequest:
    kind: Literal["text", "tone"]
    text: str
    epoch: int


class TtsTextQueue:
    def __init__(self, maxsize: int = 64) -> None:
        self._queue: asyncio.Queue[TtsRequest | None] = asyncio.Queue(maxsize=maxsize)
        self._closed = False
        self._epoch = 0

    async def put(self, text: str) -> None:
        text = text.strip()
        if self._closed or not text:
            return
        await self._queue.put(TtsRequest(kind="text", text=text, epoch=self._epoch))

    async def put_hold_tone(self) -> None:
        if self._closed:
            return
        await self._queue.put(TtsRequest(kind="tone", text="", epoch=self._epoch))

    def interrupt(self) -> None:
        if self._closed:
            return
        self._epoch += 1
        while True:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is None:
                self._queue.put_nowait(None)
                break

    def current_epoch(self) -> int:
        return self._epoch

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._queue.put(None)

    def __aiter__(self) -> "TtsTextQueue":
        return self

    async def __anext__(self) -> TtsRequest:
        request = await self._queue.get()
        if request is None:
            raise StopAsyncIteration
        return request


async def sarvam_tts_to_twilio_loop(
    websocket: WebSocket,
    tts_queue: TtsTextQueue,
    get_stream_sid: Callable[[], str | None],
) -> None:
    if not settings.sarvam_api_key:
        logger.warning("SARVAM_API_KEY is missing; TTS loop is disabled")
        async for _ in tts_queue:
            pass
        return

    if shutil.which("ffmpeg") is None:
        logger.warning("ffmpeg is missing; TTS loop is disabled")
        async for _ in tts_queue:
            pass
        return

    try:
        from sarvamai import AsyncSarvamAI
    except ImportError:
        logger.warning("sarvamai package is not installed; TTS loop is disabled")
        async for _ in tts_queue:
            pass
        return

    client = AsyncSarvamAI(api_subscription_key=settings.sarvam_api_key)

    try:
        async with client.text_to_speech_streaming.connect(
            model=settings.sarvam_tts_model,
            send_completion_event=bool_param(settings.sarvam_tts_send_completion_event),
        ) as ws:
            await ws.configure(
                target_language_code=settings.sarvam_language,
                speaker=settings.sarvam_tts_voice,
                pace=settings.sarvam_tts_pace,
                speech_sample_rate=settings.sarvam_tts_sample_rate,
                enable_preprocessing=settings.sarvam_tts_enable_preprocessing,
                output_audio_codec=settings.sarvam_tts_output_audio_codec,
                output_audio_bitrate=settings.sarvam_tts_output_audio_bitrate,
            )
            logger.info(
                "Sarvam TTS connected model=%s voice=%s language=%s sample_rate=%s",
                settings.sarvam_tts_model,
                settings.sarvam_tts_voice,
                settings.sarvam_language,
                settings.sarvam_tts_sample_rate,
            )

            async for request in tts_queue:
                if request.epoch != tts_queue.current_epoch():
                    continue
                stream_sid = await wait_for_stream_sid(get_stream_sid)
                if stream_sid is None:
                    logger.warning("Skipping TTS because Twilio streamSid is missing")
                    continue

                if request.kind == "tone":
                    await play_hold_tone(
                        websocket,
                        stream_sid,
                        request.epoch,
                        tts_queue.current_epoch,
                    )
                    continue

                await speak_text(
                    ws,
                    websocket,
                    stream_sid,
                    request.text,
                    request.epoch,
                    tts_queue.current_epoch,
                )
    except Exception:
        logger.exception("Sarvam TTS stream failed")
        async for _ in tts_queue:
            pass


async def speak_text(
    ws: object,
    websocket: WebSocket,
    stream_sid: str,
    text: str,
    request_epoch: int,
    get_current_epoch: Callable[[], int],
) -> None:
    if request_epoch != get_current_epoch():
        return
    logger.info("Sarvam TTS request text=%r", text)
    await ws.convert(text)
    await ws.flush()

    process = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        "-ar",
        "8000",
        "-ac",
        "1",
        "-f",
        "mulaw",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    send_task = asyncio.create_task(
        send_mulaw_stream_to_twilio(
            websocket,
            stream_sid,
            process,
            request_epoch,
            get_current_epoch,
        )
    )
    saw_audio = False

    try:
        while True:
            response = await ws.recv()
            if request_epoch != get_current_epoch():
                return
            response_type = getattr(response, "type", None)
            data = getattr(response, "data", None)

            if response_type == "audio":
                audio_b64 = getattr(data, "audio", "")
                if not audio_b64:
                    continue
                saw_audio = True
                if process.stdin is None:
                    raise RuntimeError("ffmpeg stdin is unavailable")
                process.stdin.write(base64.b64decode(audio_b64))
                await process.stdin.drain()
                continue

            if response_type == "event":
                logger.info("Sarvam TTS event=%s", getattr(data, "event_type", None))
                break

            if response_type == "error":
                logger.error(
                    "Sarvam TTS error code=%s message=%s",
                    getattr(data, "code", None),
                    getattr(data, "message", None) or getattr(data, "error", None),
                )
                return
    finally:
        if process.stdin is not None:
            process.stdin.close()
            with suppress(Exception):
                await process.stdin.wait_closed()

    stderr = b""
    try:
        await send_task
        _, stderr = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()

    if not saw_audio:
        logger.warning("Sarvam TTS returned no audio for text=%r", text)
        return

    if process.returncode != 0:
        raise RuntimeError(f"ffmpeg mp3->mulaw failed: {stderr.decode('utf-8', 'ignore')}")


async def play_hold_tone(
    websocket: WebSocket,
    stream_sid: str,
    request_epoch: int,
    get_current_epoch: Callable[[], int],
) -> None:
    duration_s = max(settings.hold_tone_duration_ms, 100) / 1000
    fade_out_start = max(duration_s - 0.14, 0.05)
    instrumental_filter = (
        f"sine=frequency={settings.hold_tone_frequency_hz}:sample_rate=8000:duration={duration_s}[a];"
        f"sine=frequency={int(settings.hold_tone_frequency_hz * 1.25)}:sample_rate=8000:duration={duration_s}[b];"
        f"sine=frequency={int(settings.hold_tone_frequency_hz * 1.5)}:sample_rate=8000:duration={duration_s}[c];"
        "[a][b][c]amix=inputs=3:weights='0.45 0.35 0.20',"
        "volume=0.22,"
        "afade=t=in:st=0:d=0.06,"
        f"afade=t=out:st={fade_out_start}:d=0.12"
    )
    process = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        instrumental_filter,
        "-ac",
        "1",
        "-ar",
        "8000",
        "-f",
        "mulaw",
        "pipe:1",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    mulaw_audio, stderr = await process.communicate()
    if process.returncode != 0:
        logger.warning("Hold tone generation failed: %s", stderr.decode("utf-8", "ignore"))
        return
    if request_epoch != get_current_epoch() or not mulaw_audio:
        return
    await send_mulaw_buffer_to_twilio(
        websocket,
        stream_sid,
        mulaw_audio,
        request_epoch,
        get_current_epoch,
    )


async def send_mulaw_stream_to_twilio(
    websocket: WebSocket,
    stream_sid: str,
    process: asyncio.subprocess.Process,
    request_epoch: int,
    get_current_epoch: Callable[[], int],
) -> None:
    if process.stdout is None:
        raise RuntimeError("ffmpeg stdout is unavailable")

    chunk_size = 160
    sent = 0
    pending = b""

    while True:
        piece = await process.stdout.read(chunk_size * 8)
        if request_epoch != get_current_epoch():
            return
        if not piece:
            break
        pending += piece

        while len(pending) >= chunk_size:
            if request_epoch != get_current_epoch():
                return
            chunk = pending[:chunk_size]
            pending = pending[chunk_size:]
            payload = base64.b64encode(chunk).decode("ascii")
            await websocket.send_text(
                json.dumps(
                    {
                        "event": "media",
                        "streamSid": stream_sid,
                        "media": {"payload": payload},
                    }
                )
            )
            sent += 1
            await asyncio.sleep(0.02)

    if pending:
        chunk = pending.ljust(chunk_size, b"\xff")
        payload = base64.b64encode(chunk).decode("ascii")
        await websocket.send_text(
            json.dumps(
                {
                    "event": "media",
                    "streamSid": stream_sid,
                    "media": {"payload": payload},
                }
            )
        )
        sent += 1
        await asyncio.sleep(0.02)
    logger.info("Twilio TTS audio sent streamSid=%s chunks=%s", stream_sid, sent)


async def send_mulaw_buffer_to_twilio(
    websocket: WebSocket,
    stream_sid: str,
    mulaw_audio: bytes,
    request_epoch: int,
    get_current_epoch: Callable[[], int],
) -> None:
    chunk_size = 160
    sent = 0
    for start in range(0, len(mulaw_audio), chunk_size):
        if request_epoch != get_current_epoch():
            return
        chunk = mulaw_audio[start : start + chunk_size]
        if len(chunk) < chunk_size:
            chunk = chunk.ljust(chunk_size, b"\xff")
        payload = base64.b64encode(chunk).decode("ascii")
        await websocket.send_text(
            json.dumps(
                {
                    "event": "media",
                    "streamSid": stream_sid,
                    "media": {"payload": payload},
                }
            )
        )
        sent += 1
        await asyncio.sleep(0.02)
    logger.info("Twilio hold instrumental sent streamSid=%s chunks=%s", stream_sid, sent)


async def wait_for_stream_sid(get_stream_sid: Callable[[], str | None]) -> str | None:
    for _ in range(100):
        stream_sid = get_stream_sid()
        if stream_sid:
            return stream_sid
        await asyncio.sleep(0.01)
    return None


def bool_param(value: bool) -> str:
    return "true" if value else "false"
