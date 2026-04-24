import asyncio
import json
import logging
from dataclasses import dataclass

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from config import settings
from models.intent import ConversationTurn
from models.events import TwilioStreamEvent
from services.audio import AudioBuffer, AudioConversionState, media_event_to_audio_frame
from services.booking_flow import handle_booking_turn
from services.interaction_log import log_interaction
from services.llm import decide_agent, stream_assistant_reply
from services.rag import retrieve_context
from services.session import session_store
from services.stt import SttAudioQueue, sarvam_stt_loop
from services.tts import TtsTextQueue, sarvam_tts_to_twilio_loop
from utils.sentence_splitter import split_ready_sentences
from utils.vad import VoiceActivityDetector


router = APIRouter(tags=["media-stream"])
logger = logging.getLogger("uvicorn.error")
MAX_TTS_SENTENCES_PER_TURN = 2


@dataclass(slots=True)
class CallStreamState:
    call_sid: str | None = None
    caller_phone: str | None = None
    stream_sid: str | None = None


@router.websocket("/media-stream")
async def media_stream(websocket: WebSocket) -> None:
    await websocket.accept()
    logger.info("Twilio media stream connected")

    audio_buffer = AudioBuffer()
    stt_queue = SttAudioQueue()
    transcript_queue: asyncio.Queue[str] = asyncio.Queue()
    tts_queue = TtsTextQueue()
    call_state = CallStreamState()
    conversion_state = AudioConversionState()
    vad = VoiceActivityDetector.from_settings()
    vad_task = asyncio.create_task(vad_audio_loop(audio_buffer, vad, stt_queue, tts_queue))
    stt_task = asyncio.create_task(sarvam_stt_loop(stt_queue, transcript_queue))
    conversation_task = asyncio.create_task(
        conversation_loop(transcript_queue, tts_queue, call_state)
    )
    tts_task = asyncio.create_task(
        sarvam_tts_to_twilio_loop(websocket, tts_queue, lambda: call_state.stream_sid)
    )

    try:
        await receive_audio_loop(websocket, audio_buffer, stt_queue, conversion_state, call_state)
    except WebSocketDisconnect:
        logger.info("Twilio media stream disconnected")
    except Exception:
        logger.exception("Media stream failed")
        raise
    finally:
        await audio_buffer.close()
        await vad_task
        await stt_queue.close()
        await stt_task
        conversation_task.cancel()
        await asyncio.gather(conversation_task, return_exceptions=True)
        await tts_queue.close()
        await tts_task
        if call_state.call_sid:
            await session_store.delete(call_state.call_sid)


async def receive_audio_loop(
    websocket: WebSocket,
    audio_buffer: AudioBuffer,
    stt_queue: SttAudioQueue,
    conversion_state: AudioConversionState,
    call_state: CallStreamState,
) -> None:
    frame_count = 0

    async for message in websocket.iter_text():
        event = parse_twilio_event(message)
        if event is None:
            continue

        if event.event == "media" and event.media:
            try:
                frame = media_event_to_audio_frame(event, conversion_state)
            except ValueError as exc:
                logger.warning("Skipping invalid media frame: %s", exc)
                continue

            await audio_buffer.put(frame)
            await stt_queue.put_audio(frame)
            frame_count += 1

            if should_log_frame(frame_count):
                logger.info(
                    "audio frame streamSid=%s sequence=%s chunk=%s timestamp_ms=%s "
                    "ulaw_bytes=%s pcm16_bytes=%s duration_ms=%.1f",
                    frame.stream_sid,
                    frame.sequence_number,
                    frame.chunk,
                    frame.timestamp_ms,
                    len(frame.ulaw_bytes),
                    len(frame.pcm_16k),
                    frame.duration_ms,
                )
            continue

        log_twilio_event(event)
        if event.event == "start":
            call_state.call_sid = event.start.call_sid if event.start else call_state.call_sid
            call_state.caller_phone = (
                event.start.custom_parameters.get("callerPhone") if event.start else call_state.caller_phone
            )
            call_state.stream_sid = event.stream_sid or (event.start.stream_sid if event.start else None)

        if event.event == "stop":
            await audio_buffer.close()
            return


async def conversation_loop(
    transcript_queue: asyncio.Queue[str],
    tts_queue: TtsTextQueue,
    call_state: CallStreamState,
) -> None:
    while True:
        transcript = await collect_complete_transcript(transcript_queue)
        if not transcript.strip():
            continue
        if not call_state.call_sid:
            continue

        session = await session_store.get_or_create(call_state.call_sid)
        session.call_sid = call_state.call_sid
        session.caller_phone = call_state.caller_phone
        session.stream_sid = call_state.stream_sid
        session.last_user_text = transcript
        session.turns.append(ConversationTurn(role="user", text=transcript))
        await log_interaction(
            "user_turn",
            call_state.call_sid,
            {
                "text": transcript,
                "booking_stage": session.booking_stage,
                "payment_status": session.payment_status,
            },
        )

        hold_tone_task = maybe_schedule_hold_tone(tts_queue)

        try:
            booking_responses = await handle_booking_turn(session, transcript)
        except Exception as exc:
            logger.exception("Booking flow failed for call_sid=%s", call_state.call_sid)
            booking_responses = [
                "Booking flow mein technical issue aaya hai.",
                "Kripya thodi der baad phir se koshish kariye.",
            ]
            await log_interaction(
                "booking_flow_error",
                call_state.call_sid,
                {
                    "error": str(exc),
                    "booking_stage": session.booking_stage,
                    "payment_status": session.payment_status,
                },
            )
        if session.booking_stage != "idle":
            if not booking_responses:
                booking_responses = [
                    "Booking flow active hai. Date/time batayein ya boliye 'booking cancel karo' to exit booking flow.",
                ]
            cancel_hold_tone_task(hold_tone_task)
            full_response = " ".join(booking_responses)
            for sentence in booking_responses[:MAX_TTS_SENTENCES_PER_TURN]:
                await tts_queue.put(sentence)
            session.turns.append(ConversationTurn(role="assistant", text=full_response))
            await log_interaction(
                "assistant_booking_turn",
                call_state.call_sid,
                {
                    "text": full_response,
                    "booking_stage": session.booking_stage,
                    "payment_status": session.payment_status,
                    "payment_link_id": session.payment_link_id,
                    "payment_link_url": session.payment_link_url,
                    "booking_trace": session.booking_trace,
                },
            )
            session.booking_trace = None
            await session_store.save(call_state.call_sid, session)
            continue

        if booking_responses:
            cancel_hold_tone_task(hold_tone_task)
            full_response = " ".join(booking_responses)
            for sentence in booking_responses[:MAX_TTS_SENTENCES_PER_TURN]:
                await tts_queue.put(sentence)
            session.turns.append(ConversationTurn(role="assistant", text=full_response))
            await log_interaction(
                "assistant_booking_turn",
                call_state.call_sid,
                {
                    "text": full_response,
                    "booking_stage": session.booking_stage,
                    "payment_status": session.payment_status,
                    "payment_link_id": session.payment_link_id,
                    "payment_link_url": session.payment_link_url,
                    "booking_trace": session.booking_trace,
                },
            )
            session.booking_trace = None
            await session_store.save(call_state.call_sid, session)
            continue

        decision = await decide_agent(session, transcript)
        session.active_agent = decision.agent
        session.language = decision.language

        should_use_rag = decision.should_use_rag or is_timing_query(transcript)
        rag_context = retrieve_context(transcript) if should_use_rag else []
        logger.info(
            "Agent routed call_sid=%s agent=%s language=%s rag=%s reason=%s",
            session.call_sid,
            decision.agent,
            decision.language,
            bool(rag_context),
            decision.reason,
        )
        await log_interaction(
            "agent_decision",
            call_state.call_sid,
            {
                "agent": decision.agent,
                "language": decision.language,
                "should_use_rag": decision.should_use_rag,
                "reason": decision.reason,
            },
        )

        full_response = ""
        sentence_buffer = ""
        spoken_sentences = 0
        async for chunk in stream_assistant_reply(session, transcript, rag_context):
            full_response += chunk
            sentence_buffer += chunk
            ready_sentences, sentence_buffer = split_ready_sentences(sentence_buffer)
            for sentence in ready_sentences:
                if spoken_sentences >= MAX_TTS_SENTENCES_PER_TURN:
                    continue
                await tts_queue.put(sentence)
                spoken_sentences += 1

        tail = sentence_buffer.strip()
        if tail and spoken_sentences < MAX_TTS_SENTENCES_PER_TURN:
            await tts_queue.put(tail)
            full_response += "" if tail in full_response else tail

        cancel_hold_tone_task(hold_tone_task)
        full_response = full_response.strip() or "Main aapki madad ke liye yahan hoon."
        session.turns.append(ConversationTurn(role="assistant", text=full_response))
        await log_interaction(
            "assistant_turn",
            call_state.call_sid,
            {
                "text": full_response,
                "booking_stage": session.booking_stage,
                "payment_status": session.payment_status,
            },
        )
        await session_store.save(call_state.call_sid, session)


async def collect_complete_transcript(transcript_queue: asyncio.Queue[str]) -> str:
    parts = [await transcript_queue.get()]

    while True:
        try:
            part = await asyncio.wait_for(transcript_queue.get(), timeout=0.9)
        except asyncio.TimeoutError:
            break
        parts.append(part)

    normalized_parts: list[str] = []
    for raw_part in parts:
        part = " ".join(raw_part.split()).strip()
        if not part:
            continue
        if normalized_parts:
            previous = normalized_parts[-1]
            if part == previous:
                continue
            if previous in part:
                normalized_parts[-1] = part
                continue
            if part in previous:
                continue
        normalized_parts.append(part)

    if not normalized_parts:
        return ""

    if len(normalized_parts) > 1:
        logger.info("Merged transcript parts=%s merged=%r", normalized_parts, " ".join(normalized_parts))

    return " ".join(normalized_parts)


async def vad_audio_loop(
    audio_buffer: AudioBuffer,
    vad: VoiceActivityDetector,
    stt_queue: SttAudioQueue,
    tts_queue: TtsTextQueue,
) -> None:
    frame_count = 0

    async for frame in audio_buffer:
        frame_count += 1
        result = vad.process(frame.pcm_16k)

        if result.transition == "speech_start":
            logger.info(
                "VAD speech_start streamSid=%s sequence=%s rms=%s probability=%.3f",
                frame.stream_sid,
                frame.sequence_number,
                result.rms,
                result.probability,
            )
            tts_queue.interrupt()
            continue

        if result.transition == "speech_end":
            logger.info(
                "VAD speech_end streamSid=%s sequence=%s silence_ms=%.1f",
                frame.stream_sid,
                frame.sequence_number,
                result.silence_ms,
            )
            await stt_queue.flush()
            continue

        if should_log_frame(frame_count):
            logger.info(
                "VAD frame streamSid=%s sequence=%s active=%s raw=%s rms=%s "
                "probability=%.3f silence_ms=%.1f",
                frame.stream_sid,
                frame.sequence_number,
                result.speech_active,
                result.raw_speech,
                result.rms,
                result.probability,
                result.silence_ms,
            )


def parse_twilio_event(message: str) -> TwilioStreamEvent | None:
    try:
        data = json.loads(message)
    except Exception:
        logger.warning("Received non-Twilio WebSocket message: %s", message[:500])
        return None

    try:
        return TwilioStreamEvent.model_validate(data)
    except Exception:
        logger.warning("Received unsupported Twilio WebSocket message: %s", message[:500])
        return None


def log_twilio_event(event: TwilioStreamEvent) -> None:
    logger.info(
        "event=%s streamSid=%s sequence=%s",
        event.event,
        event.stream_sid or (event.start.stream_sid if event.start else None),
        event.sequence_number,
    )


def should_log_frame(frame_count: int) -> bool:
    return settings.vad_log_every_n_frames > 0 and frame_count % settings.vad_log_every_n_frames == 0


def is_timing_query(text: str) -> bool:
    lowered = text.lower()
    timing_markers = (
        "timing",
        "time",
        "hours",
        "open",
        "close",
        "working hour",
        "clinic timing",
        "subah",
        "shaam",
        "kitne baje",
        "kab khulta",
        "kab band",
    )
    return any(marker in lowered for marker in timing_markers)


def maybe_schedule_hold_tone(tts_queue: TtsTextQueue) -> asyncio.Task[None] | None:
    if not settings.hold_tone_enabled:
        return None
    return asyncio.create_task(queue_hold_tone_after_delay(tts_queue))


def cancel_hold_tone_task(task: asyncio.Task[None] | None) -> None:
    if task is None or task.done():
        return
    task.cancel()


async def queue_hold_tone_after_delay(tts_queue: TtsTextQueue) -> None:
    try:
        await asyncio.sleep(max(settings.hold_tone_delay_ms, 0) / 1000)
        await tts_queue.put_hold_tone()
    except asyncio.CancelledError:
        return
