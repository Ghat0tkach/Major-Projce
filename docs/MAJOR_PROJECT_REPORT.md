# AI-Powered Voice Support for Clinics

## Certificate-I

This is to certify that the project titled **"AI-Powered Voice Support for Clinics"** has been carried out as a major project in partial fulfillment of the requirements for the award of the degree in engineering/computer applications. The work presented in this report is an original implementation focused on real-time telephony, multilingual speech processing, appointment workflow automation, and payment-assisted conversational support.

## Certificate-II

This is to certify that the implementation, experimentation, and documentation submitted in this report represent authentic work performed under guidance. All external APIs and libraries used in the project are duly acknowledged in references.

## Certificate-III

This report is approved for submission as a final major project document subject to institutional formatting and viva requirements.

## Declaration

I hereby declare that the work presented in this report is my/our own and has been developed for academic purposes. Any previously published work or third-party resources have been acknowledged in the reference section.

## Acknowledgement

We sincerely thank our project guide, department faculty, and peers for support throughout the design and implementation phases. We also acknowledge the role of open-source communities and API documentation providers (FastAPI, Twilio, Google Gemini, Sarvam AI, Razorpay, and related tools) in helping us build and validate this system.

## Abstract

Traditional clinic support lines are often overloaded, resulting in missed calls, delayed responses, and poor patient experience. This project presents a practical AI voice assistant that receives live phone calls, processes caller speech in real time, understands intent, retrieves clinic information, supports appointment booking, and guides users toward payment completion.

The solution is designed as a production-oriented asynchronous backend using FastAPI. Twilio Voice Media Streams is used as the telephony transport layer. Audio is streamed in 20 ms mu-law frames, decoded and resampled for speech processing, and sent to streaming speech-to-text (STT). Transcribed text is routed through a lightweight multi-agent decision system (reception, billing, urgent), and responses are generated with an LLM. The assistant can leverage knowledge-base context for grounded answers (e.g., clinic timings). Generated responses are converted back to speech through streaming text-to-speech (TTS) and played to the caller through Twilio.

The project also includes appointment booking orchestration with deterministic slot logic, payment link generation through Razorpay, webhook-based payment confirmation, and optional outbound link sharing via Twilio messaging. In addition, the project vision includes a clinic-facing UI/dashboard where staff can update clinic information used as AI context and monitor available bookings and recent payments in one place. Session-aware conversational state is maintained per call. Practical reliability improvements such as barge-in interruption (caller can interrupt bot speech), transcript merging, bounded speech output, and graceful fallback behavior are included.

This report documents architecture, implementation details, module-level code design, execution flow, testing approach, observed runtime behavior, limitations, and future roadmap for scaling into a robust clinic communication platform.

## Table of Contents

1. Introduction  
2. Literature Review and Problem Formulation  
3. Theoretical Concept  
4. Proposed Model  
5. Experimental Results  
6. Conclusion  
7. References  
8. Annexure

---

## Chapter 1: Introduction

### 1.1 Background

Healthcare front-desk operations often suffer from repetitive queries (timings, doctor availability, fees), high call volume at peak hours, and delayed response for urgent triage. Small and mid-sized clinics usually cannot maintain 24x7 manual call centers. Voice AI offers a way to automate frequent interactions while allowing escalation for critical cases.

### 1.2 Motivation

The core motivation behind this project is to create a **real-time voice-first assistant** that:

- answers incoming patient calls automatically,
- understands multilingual/hinglish interactions,
- provides reliable clinic information from a controlled knowledge base,
- supports appointment booking and payment workflow,
- reduces receptionist workload while improving response consistency.

### 1.3 Problem Statement

Design and implement a robust voice support system for clinics that can:

1. handle real-time call audio streams,
2. perform low-latency STT and TTS,
3. route user queries by intent (reception/billing/urgent),
4. retrieve clinic details accurately,
5. automate booking and payment confirmation flow,
6. remain resilient under practical API/network limitations.

### 1.4 Objectives

- Build an end-to-end telephony-to-AI pipeline.
- Keep latency acceptable for natural call conversation.
- Enable grounded responses for clinic policy/timing questions.
- Maintain deterministic business logic for booking/payment.
- Add operational safety via fallbacks and interruption control.
- Provide modular architecture suitable for future expansion.

### 1.5 Scope

In scope:

- FastAPI backend with Twilio inbound voice integration.
- Real-time WebSocket media pipeline.
- Sarvam streaming STT/TTS integration.
- Gemini-backed conversational decision/response generation.
- Lightweight RAG over local clinic documents.
- Appointment and payment flow integration with Razorpay.
- Clinic admin UI capability for maintaining context content and viewing booking/payment summaries.

Out of scope (for current implementation):

- Multi-clinic tenant isolation.
- Full EHR/HIS integration.
- Human handoff dashboard with agent UI.
- Full observability stack (traces/metrics dashboards).

---

## Chapter 2: Literature Review and Problem Formulation

### 2.1 Literature Review

Modern conversational systems for voice support are typically composed of:

1. **Telephony ingress** (SIP/PSTN connectors, programmable voice APIs),
2. **Streaming speech processing** (STT and TTS),
3. **Dialogue intelligence** (intent + generation),
4. **Business process orchestrators** (bookings, payments, notifications),
5. **Persistence/analytics** for operational reliability.

Recent industry trends demonstrate:

- event-driven async backends for real-time media handling,
- hybrid architecture combining LLM flexibility and deterministic workflows,
- multilingual speech capabilities for regional adoption,
- low-latency streaming over batch generation for natural conversations,
- retrieval-grounded responses to reduce factual drift.

### 2.2 Gaps in Existing Approaches

- Many demo systems remain chatbot-only and do not handle real phone calls.
- Fully LLM-driven transactional flows produce inconsistent states.
- Lack of barge-in handling causes poor user experience in voice calls.
- Billing/payment confirmation is often not integrated into voice loop.
- Operational resilience under model quota errors is under-addressed.

### 2.3 Problem Formulation

Given a live call stream `A(t)` from Twilio:

1. Decode and transform audio for STT readiness.
2. Detect speech boundaries in low-latency windows.
3. Convert user speech segment `U_i` into transcript `T_i`.
4. Compute decision tuple `D_i = {agent, language, rag_flag}`.
5. Produce response text `R_i` using business rules + LLM context.
6. Synthesize and stream speech output `S_i` back to call.
7. Maintain transactional integrity for booking/payment state machine.

Optimization goals:

- low response latency,
- high response relevance,
- deterministic booking status transitions,
- graceful behavior under external API failures.

---

## Chapter 3: Theoretical Concept

### 3.1 System Design Paradigm

The project follows an **asynchronous event-driven architecture**. Every call session runs as a set of concurrent loops:

- media receive loop,
- VAD loop,
- STT sender/receiver loop,
- conversation loop,
- TTS loop.

This allows full-duplex behavior while preserving per-call session context.

### 3.2 Multi-Agent Conversational Routing

A compact routing layer classifies utterances into:

- **reception** (timings, availability, general support),
- **billing** (payment, refund, charges),
- **urgent** (critical symptoms/escalation).

This decomposition improves consistency versus unrestricted free-form generation.

### 3.3 Hybrid Intelligence Principle

The architecture intentionally blends:

- **LLM intelligence** for language flexibility and conversational quality,
- **deterministic logic** for critical workflows (slots, bookings, payment state).

This hybrid model is essential for production reliability in transactional healthcare interactions.

### 3.4 Retrieval-Grounded Response Mechanism

For policy/timing queries, relevant chunks are retrieved from local documents and injected into prompt context. This constrains responses toward known clinic information.

### 3.5 Voice Interaction Dynamics

Natural voice interfaces require:

- quick turn detection,
- bounded output lengths,
- barge-in support (caller interrupt capability),
- robust disconnect handling.

The project implements these dynamics to reduce perceived "stuck conversation" behavior.

---

## Chapter 4: Proposed Model

### 4.1 Architecture Overview

#### 4.1.1 Major Components

1. **API Layer**: FastAPI routes for incoming calls, media stream, and webhooks.  
2. **Audio Layer**: Twilio payload decode, mu-law to PCM conversion, resampling.  
3. **Speech Layer**: Sarvam STT and TTS streaming clients.  
4. **Decision Layer**: Gemini-based routing and response generation with fallback.  
5. **RAG Layer**: local document chunking and term-overlap retrieval.  
6. **Business Layer**: booking state machine and payment integration.  
7. **State Layer**: per-call in-memory session store.

#### 4.1.2 End-to-End Call Flow

1. Caller dials clinic number.
2. Twilio hits `/incoming-call`.
3. App responds with TwiML `<Connect><Stream>`.
4. Twilio opens WebSocket `/media-stream`.
5. Audio frames are decoded and sent to STT.
6. Transcript is routed and response generated.
7. TTS audio streamed back to caller.
8. Booking/payment flow updates session and storage.

### 4.2 Module-Wise Implementation

#### 4.2.1 Application Bootstrap (`main.py`)

The app initializes FastAPI and attaches three routers:

- `calls_router`
- `stream_router`
- `webhooks_router`

It also provides `/health` for service readiness checks.

#### 4.2.2 Configuration Management (`config.py`)

Configuration is centralized using `pydantic-settings`. This includes:

- telephony settings,
- model/provider settings,
- STT/TTS controls,
- booking/payment parameters,
- VAD thresholds.

A computed field derives Twilio media stream URL (`ws://` or `wss://`) from base URL.

#### 4.2.3 Incoming Call Router (`routers/calls.py`)

When Twilio posts call metadata:

- `CallSid` and `From` are extracted,
- optional greeting is spoken,
- media stream is opened with custom parameters (`callSid`, `callerPhone`).

This metadata powers session binding and booking personalization downstream.

#### 4.2.4 Streaming Router (`routers/stream.py`)

This is the orchestration core.

Key responsibilities:

- accept Twilio media WebSocket,
- parse stream events,
- process media frames,
- maintain call state,
- run async pipelines for VAD/STT/TTS/conversation,
- handle session cleanup on disconnect.

Important quality enhancements implemented:

- transcript part merging,
- max spoken sentences per turn,
- timing-query forced RAG,
- barge-in interrupt on speech start.

#### 4.2.5 Audio Processing (`services/audio.py`)

The module transforms raw Twilio payload:

- base64 decode,
- mu-law to linear PCM (8 kHz),
- resample to 16 kHz for VAD/STT,
- package into typed `AudioFrame`.

This design cleanly separates transport format from processing format.

#### 4.2.6 Speech-to-Text (`services/stt.py`)

The STT loop:

- opens Sarvam streaming connection,
- sends PCM frames continuously,
- sends `flush()` on speech-end boundary,
- receives transcripts/events/errors asynchronously,
- publishes transcript text to conversation queue.

#### 4.2.7 Text-to-Speech (`services/tts.py`)

The TTS loop:

- sends assistant text to Sarvam TTS,
- receives audio chunks,
- transcodes MP3 to mu-law via ffmpeg stream,
- sends Twilio media packets with real-time pacing.

Recent interruption support is implemented through **epoch-based invalidation**:

- each queued utterance carries epoch id,
- speech-start increments epoch and drops old queue,
- sender stops when epoch mismatch is observed.

#### 4.2.8 LLM and Agent Logic (`services/llm.py`)

Gemini is used for:

- intent/agent classification with strict JSON schema,
- streaming response generation.

Fallback logic exists when model is unavailable/quota-limited:

- temporary backoff,
- heuristic routing and reply generation.

This prevents full pipeline collapse on provider-side issues.

#### 4.2.9 RAG Retrieval (`services/rag.py`)

The retrieval layer:

- loads docs from `knowledge_base/docs`,
- normalizes and chunks text,
- computes overlap score using token intersection,
- returns top matching chunks.

For current major-project scope, this lightweight retriever is sufficient and explainable.

#### 4.2.10 Session Management (`services/session.py`)

Session state is maintained per call SID:

- active agent,
- language,
- booking stage,
- payment metadata,
- dialogue turns.

An async lock protects concurrent access updates.

#### 4.2.11 Booking and Payment Flow (`services/booking.py`, `services/booking_flow.py`, `services/payment.py`)

Booking implementation combines:

- date parsing (English + Hindi month support),
- nearest slot selection,
- CSV persistence,
- booking state transitions,
- Razorpay payment link creation,
- webhook-driven confirmation,
- optional SMS link delivery.

The `booking_stage` state machine:

- `idle`
- `offer_pending`
- `awaiting_payment`
- `confirmed`

This deterministic stage control is critical for avoiding inconsistent payment confirmations.

#### 4.2.12 Payment Webhook (`routers/webhooks.py`)

The webhook endpoint:

- validates HMAC signature,
- processes `payment_link.paid` events,
- marks booking as confirmed.

This allows asynchronous payment confirmation independent of active call status.

#### 4.2.13 Clinic Admin UI (Operational Layer)

For deployment and operations, the project includes a clinic-facing UI concept/module with the following responsibilities:

- allow clinic staff to add/update context information (timings, doctors, fees, policies),
- publish that data to the knowledge source used by the assistant,
- display available booking slots and current booking states,
- show recent payment activity and confirmation status.

This operational layer is important for non-technical users because clinic teams can keep assistant answers up to date without editing source files directly.

### 4.3 Data Model and Key Structures

Core typed models include:

- `AgentDecision`
- `ConversationTurn`
- `SessionState`
- `AudioFrame`
- `BookingRecord`

Typed models improve validation, maintainability, and debugging.

### 4.4 Algorithms

#### 4.4.1 Speech-Boundary Driven Processing

`speech_start` and `speech_end` transitions from VAD are used to:

- interrupt speaking bot output on user barge-in,
- trigger STT flush for final transcript confidence.

#### 4.4.2 Slot Prioritization

Given requested date and optional time hint:

1. parse date,
2. detect preferred slot candidate,
3. reorder slots based on proximity,
4. choose first non-booked slot.

#### 4.4.3 Query-Driven Context Enforcement

If transcript contains timing markers ("timing", "hours", "kitne baje", etc.), retrieval is enforced regardless of model routing flag. This improves factual grounding for high-frequency reception queries.

### 4.5 Relevant Code Excerpts

#### 4.5.1 Twilio Incoming Call Stream Binding

```python
@router.post("/incoming-call")
async def incoming_call(request: Request) -> Response:
    body = (await request.body()).decode("utf-8")
    form = parse_qs(body)
    call_sid = form.get("CallSid", [""])[0]
    caller_phone = form.get("From", [""])[0]

    response = VoiceResponse()
    connect = Connect()
    stream = connect.stream(url=settings.media_stream_url)
    if call_sid:
        stream.parameter(name="callSid", value=call_sid)
    if caller_phone:
        stream.parameter(name="callerPhone", value=caller_phone)
    response.append(connect)
    return Response(content=str(response), media_type="application/xml")
```

#### 4.5.2 Media Stream Orchestration

```python
@router.websocket("/media-stream")
async def media_stream(websocket: WebSocket) -> None:
    await websocket.accept()
    audio_buffer = AudioBuffer()
    stt_queue = SttAudioQueue()
    transcript_queue: asyncio.Queue[str] = asyncio.Queue()
    tts_queue = TtsTextQueue()

    vad_task = asyncio.create_task(vad_audio_loop(audio_buffer, vad, stt_queue, tts_queue))
    stt_task = asyncio.create_task(sarvam_stt_loop(stt_queue, transcript_queue))
    conversation_task = asyncio.create_task(conversation_loop(transcript_queue, tts_queue, call_state))
    tts_task = asyncio.create_task(sarvam_tts_to_twilio_loop(websocket, tts_queue, lambda: call_state.stream_sid))
```

#### 4.5.3 Barge-In Interruption

```python
if result.transition == "speech_start":
    logger.info("VAD speech_start streamSid=%s sequence=%s ...", frame.stream_sid, frame.sequence_number)
    tts_queue.interrupt()
    continue
```

#### 4.5.4 STT Streaming Send/Flush

```python
async for item in stt_queue:
    if item.type == "flush":
        await ws.flush()
        continue
    audio_b64 = base64.b64encode(item.frame.pcm_16k).decode("ascii")
    await ws.transcribe(audio=audio_b64, encoding=settings.sarvam_stt_message_encoding, sample_rate=settings.sarvam_stt_sample_rate)
```

#### 4.5.5 Booking Confirmation with Payment Link

```python
booking = create_pending_booking(session.booking_date, session.booking_slot, session.caller_phone)
payment_link = await create_payment_link(
    amount_inr=settings.appointment_fee_inr,
    customer_phone=session.caller_phone,
    description=f"Clinic appointment for {session.booking_date} at {session.booking_slot}",
)
attach_payment_link(booking.booking_id, payment_link.get("id", ""), payment_link.get("short_url") or "")
```

### 4.6 Tools and Technology Stack

- **Backend**: FastAPI, Uvicorn  
- **Telephony**: Twilio Programmable Voice + Media Streams  
- **LLM**: Google Gemini (streaming + routing)  
- **Speech**: Sarvam AI (STT + TTS)  
- **Payments**: Razorpay API + webhook signature verification  
- **Messaging**: Twilio SMS  
- **Storage**: In-memory session store + CSV booking file  
- **HTTP client**: httpx  
- **Audio conversion**: audioop + ffmpeg  
- **Language**: Python 3.13 environment

### 4.7 Security and Reliability Considerations

- secrets are environment-based (`.env`) rather than hardcoded,
- webhook requests use HMAC signature validation,
- external provider failures trigger fallback behavior,
- bounded TTS output reduces user lock-in,
- disconnect handling and task cancellation are integrated.

---

## Chapter 5: Experimental Results

### 5.1 Experimental Setup

Environment:

- macOS development setup,
- local FastAPI server on port 8000,
- public tunnel using ngrok,
- Twilio number configured for `/incoming-call`.

### 5.2 Functional Test Cases

#### Test Case 1: Service Health

Input: `GET /health`  
Expected: `{"status":"ok"}`  
Observed: Pass

#### Test Case 2: Inbound Call Bootstrap

Input: Twilio POST to `/incoming-call`  
Expected: valid TwiML with `<Connect><Stream>`  
Observed: Pass

#### Test Case 3: Media WebSocket Flow

Input: live call audio stream  
Expected: media event parsing + frame logs  
Observed: Pass

#### Test Case 4: STT Transcript

Input: spoken Hindi/Hinglish phrase  
Expected: transcript events in logs  
Observed: Pass

#### Test Case 5: Conversational Response

Input: "clinic timing kya hai?"  
Expected: reception routing + grounded answer  
Observed: Pass after forcing timing-query RAG

#### Test Case 6: Barge-In Handling

Input: user starts speaking during assistant playback  
Expected: queued/ongoing speech interrupted  
Observed: improved behavior with epoch interrupt strategy

#### Test Case 7: Booking Start

Input: "appointment book karna hai kal"  
Expected: slot offer and confirmation prompt  
Observed: Pass

#### Test Case 8: Payment Link Creation

Input: user confirms booking  
Expected: Razorpay payment link + message dispatch  
Observed: Pass (subject to valid payment keys)

#### Test Case 9: Webhook Confirmation

Input: `payment_link.paid` webhook event with valid signature  
Expected: booking marked confirmed  
Observed: Pass

### 5.3 Observed Runtime Issues and Resolution

#### Issue A: Gemini 404 model-not-found

Cause: unsupported model name in config.  
Fix: use supported model identifier (`gemini-2.5-flash`).

#### Issue B: Gemini 429 quota exceeded

Cause: project quota/rate limits.  
Fix: project quota adjustment + fallback behavior.

#### Issue C: Perceived call "stuck"

Cause: long queued TTS and no interruption.  
Fix: barge-in interrupt + max spoken sentences per turn.

#### Issue D: TTS/STT exceptions at call stop

Cause: websocket closure during active async tasks.  
Fix: graceful shutdown path and tolerant exception handling.

### 5.4 Performance Discussion

The practical response latency is composed of:

1. speech-end detection delay,
2. STT processing + transcript emission,
3. LLM routing/generation time,
4. TTS generation + transcoding + playback pacing.

Latency is acceptable for prototype and major-project demonstration. Further reduction is possible via:

- tighter sentence buffering strategy,
- faster model profile for short responses,
- adaptive turn-length control by intent type.

### 5.5 Result Summary

- End-to-end speech-to-speech conversation: achieved.
- Intent-aware and multilingual support: achieved.
- Clinic info grounding with local docs: achieved.
- Booking + payment workflow: achieved.
- Runtime stability improved with interruption and fallback controls.

### 5.6 Case Studies

#### Case Study 1: General Clinic Timing Query

Scenario: A caller asks in Hinglish, "Clinic kitne baje khulta hai?"  
System behavior:

1. STT captures the spoken query.
2. Router selects reception agent.
3. Timing markers trigger context retrieval from clinic document.
4. Assistant returns grounded answer in Hinglish.

Outcome: Caller receives accurate and concise timing information without receptionist intervention.

#### Case Study 2: Appointment Booking and Payment

Scenario: Caller asks to book an appointment for tomorrow evening.  
System behavior:

1. Booking keywords activate booking flow.
2. Requested date/time is parsed and nearest available slot is found.
3. Caller confirms slot; system creates pending booking.
4. Razorpay payment link is generated and sent by message.
5. On webhook payment confirmation, booking status becomes confirmed.

Outcome: Complete booking-to-payment loop executes with auditable state transitions.

#### Case Study 3: Interrupting Long Assistant Response (Barge-In)

Scenario: Assistant starts speaking a long response and caller interrupts mid-playback.  
System behavior:

1. VAD detects `speech_start` from caller.
2. TTS queue interrupt invalidates pending/ongoing assistant speech.
3. New caller utterance is transcribed and processed as latest turn.

Outcome: Reduced "stuck conversation" effect and better real-call interaction quality.

#### Case Study 4: LLM Quota/Model Failure Resilience

Scenario: Gemini returns model-not-found or rate-limit error.  
System behavior:

1. LLM error is caught.
2. Backoff is applied.
3. Heuristic fallback routing/reply prevents hard failure.

Outcome: Conversation remains functional even when external LLM provider is unstable.

---

## Chapter 6: Conclusion

### 6.1 Conclusion

This major project successfully demonstrates a practical AI voice support platform tailored for clinic operations. The solution bridges telephony, streaming speech intelligence, conversational decisioning, retrieval grounding, and transactional booking/payment workflows into one coherent system.

A key contribution of this work is the **hybrid approach**:

- conversational flexibility from LLM and speech models,
- deterministic correctness for booking/payment logic.

This makes the system both user-friendly and operationally reliable for real-world front-desk automation scenarios.

### 6.2 Scope for Future Study

1. Multi-provider LLM failover (Gemini + Groq + local fallback).
2. Multi-clinic onboarding with per-clinic policy docs and timings.
3. Full clinic admin dashboard for context management, booking board, and payment analytics.
4. Persistent database-backed session and analytics store.
5. Upgrade from current simple file-based context retrieval to advanced RAG (embeddings + semantic ranking) for larger knowledge bases.
6. WhatsApp-first communication model for reminders, confirmations, support, and follow-up conversations.
7. Direct booking link integrations (Calendly and similar schedulers) in addition to internal slot booking.
8. Fine-grained observability dashboards for latency and success rates.
9. Intelligent escalation for medically urgent patterns.
10. Human handoff interface and operator transfer support.

### 6.3 Improvements Roadmap

#### Short-Term (0-2 Months)

- strengthen prompt and response quality for reception/billing/urgent flows,
- add startup diagnostics for model/quota/config health,
- improve webhook/event audit logging for booking and payment transitions,
- tighten fallback messaging to avoid repetitive responses.

#### Mid-Term (2-6 Months)

- ship clinic admin UI for context editing, booking board, and payment dashboard,
- move session and booking state from in-memory/CSV to persistent database,
- introduce WhatsApp-first flows for reminders, support, and status updates,
- integrate booking links (Calendly and similar schedulers) as optional pathways.

#### Long-Term (6-12 Months)

- upgrade simple retrieval to full semantic RAG with embeddings and re-ranking,
- multi-provider orchestration (Gemini + Groq + local fallback) with policy-based routing,
- implement human handoff console with live conversation context,
- production observability stack with SLOs, tracing, and alerting.

---

## Chapter 7: References

1. FastAPI Documentation. [https://fastapi.tiangolo.com/](https://fastapi.tiangolo.com/)  
2. Twilio Voice Media Streams Documentation. [https://www.twilio.com/docs/voice/media-streams](https://www.twilio.com/docs/voice/media-streams)  
3. Google Gemini API Documentation. [https://ai.google.dev/](https://ai.google.dev/)  
4. Sarvam AI Speech APIs Documentation.  
5. Razorpay Payment Links API Documentation. [https://razorpay.com/docs/api/payment-links/](https://razorpay.com/docs/api/payment-links/)  
6. Pydantic and pydantic-settings documentation. [https://docs.pydantic.dev/](https://docs.pydantic.dev/)  
7. Python Asyncio Documentation. [https://docs.python.org/3/library/asyncio.html](https://docs.python.org/3/library/asyncio.html)

---

## Chapter 8: Annexure

### Annexure A: Current `clinic.txt` Knowledge Base Content

```text
Clinic Information

Clinic Name: Sunrise Family Clinic
Address: 12 Health Street, Downtown
Phone: +91-98765-43210
Email: contact@sunriseclinic.com

Working Hours:
- Monday to Friday: 9:00 AM - 1:00 PM, 4:00 PM - 8:00 PM
- Saturday: 9:00 AM - 2:00 PM
- Sunday: Closed

Doctor Consultation Timings:
- General Physician: 10:00 AM - 1:00 PM, 5:00 PM - 8:00 PM
- Pediatrician: Tuesday, Thursday, Saturday (11:00 AM - 1:00 PM)
```

### Annexure B: Sample `.env` Variables (Sanitized)

```env
LLM_PROVIDER=gemini
GEMINI_MODEL=gemini-2.5-flash
SARVAM_STT_MODEL=saaras:v3
SARVAM_TTS_MODEL=bulbul:v3
REDIS_URL=redis://localhost:6379
CHROMA_PERSIST_DIR=./knowledge_base/chroma_store
BOOKINGS_CSV_PATH=./data/bookings.csv
BASE_URL=https://your-ngrok-domain.ngrok-free.app
```

### Annexure C: Suggested Viva Questions

1. Why did you choose asynchronous architecture for this system?  
2. Why is deterministic logic preferred for booking over fully LLM-generated decisions?  
3. How is barge-in implemented technically in your code?  
4. How does the system recover from LLM quota or model errors?  
5. How are payment webhooks authenticated?  
6. What are the main production risks and mitigation plans?

### Annexure D: Contribution Summary (for project defense)

- Built telephony-call intake and media streaming integration.
- Implemented speech pipeline (decode, STT, TTS, sendback).
- Added conversational routing and response generation layer.
- Integrated booking and payment state flow.
- Added runtime robustness features (interrupts, bounded outputs, fallback).
- Prepared technical documentation and chapterized report.

