import json
import logging
from datetime import date
from typing import AsyncIterator

from groq import AsyncGroq

from config import settings
from models.intent import BookingToolDecision
from models.intent import AgentDecision, BookingExtraction, ConversationTurn, SessionState


logger = logging.getLogger("uvicorn.error")


SYSTEM_PROMPT = """You are a phone-call AI assistant for a clinic.
You operate as an internal multi-agent system with these roles:
- reception: appointments, timings, doctor availability, general clinic questions
- billing: charges, invoices, payment questions, refunds
- urgent: emergencies, severe symptoms, escalation, immediate attention

Rules:
- Speak naturally for a phone call.
- Keep replies short: maximum 2 sentences.
- Reply in the same language used by the caller in their latest message.
- Be calm, helpful, and direct.
- If context from the knowledge base is provided, use it faithfully.
- If the issue sounds medically urgent, prioritize the urgent agent.
- Do not claim booking/payment success unless it is explicitly confirmed by system state.
"""


def get_groq_client() -> AsyncGroq | None:
    if not settings.groq_api_key:
        return None
    return AsyncGroq(api_key=settings.groq_api_key)


async def decide_agent(session: SessionState, user_text: str) -> AgentDecision:
    return await decide_agent_with_groq_or_heuristic(user_text)


async def decide_agent_with_groq_or_heuristic(user_text: str) -> AgentDecision:
    client = get_groq_client()
    if client is None:
        return heuristic_decision(user_text)

    prompt = f"""
Classify this clinic-support caller message into one agent.
Return strict JSON only.

Message: {user_text}

Schema:
{{
  "agent": "reception" | "billing" | "urgent",
  "reason": "short reason",
  "language": "english" | "hindi" | "hinglish",
  "should_use_rag": true | false,
  "summary": "short summary"
}}
"""
    try:
        completion = await client.chat.completions.create(
            model=settings.groq_model,
            messages=[
                {"role": "system", "content": "You are a strict JSON classifier. Output valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=256,
            top_p=1.0,
            stream=False,
        )
        content = completion.choices[0].message.content if completion.choices else "{}"
        text = cleanup_json_text(content or "{}")
        payload = parse_json_object(text)
        normalized = normalize_agent_decision_payload(payload, user_text)
        return AgentDecision.model_validate(normalized)
    except Exception:
        logger.exception("Groq routing failed, using heuristic fallback")
        return heuristic_decision(user_text)


async def stream_assistant_reply(
    session: SessionState,
    user_text: str,
    rag_context: list[str],
) -> AsyncIterator[str]:
    client = get_groq_client()
    if client is None:
        yield heuristic_reply(session.active_agent, user_text, rag_context)
        return

    context_block = "\n\n".join(rag_context) if rag_context else "None"
    messages = build_groq_messages(session, user_text, context_block)
    try:
        stream = await client.chat.completions.create(
            model=settings.groq_model,
            messages=messages,
            temperature=0.4,
            max_tokens=512,
            top_p=0.9,
            stream=True,
        )
        async for chunk in stream:
            delta = ""
            if chunk.choices and chunk.choices[0].delta:
                delta = chunk.choices[0].delta.content or ""
            if delta:
                yield delta
    except Exception:
        logger.exception("Groq response generation failed")
        yield heuristic_reply(session.active_agent, user_text, rag_context)


async def extract_booking_entities(
    user_text: str,
    available_slots: list[str],
) -> BookingExtraction | None:
    client = get_groq_client()
    if client is None:
        return None

    today_iso = date.today().isoformat()
    prompt = f"""
Extract structured booking details from this caller message.
Return strict JSON only.

Today date (ISO): {today_iso}
Allowed preferred_slot values: {available_slots}

Message: {user_text}

Schema:
{{
  "date_iso": "YYYY-MM-DD" | null,
  "preferred_slot": one of allowed preferred_slot values | null,
  "confidence": number between 0 and 1,
  "missing_fields": ["date" | "time"],
  "notes": "short note"
}}
"""
    try:
        completion = await client.chat.completions.create(
            model=settings.groq_model,
            messages=[
                {"role": "system", "content": "You extract booking entities and output strict JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            max_tokens=256,
            top_p=1.0,
            stream=False,
        )
        content = completion.choices[0].message.content if completion.choices else "{}"
        text = cleanup_json_text(content or "{}")
        return BookingExtraction.model_validate_json(text)
    except Exception:
        logger.exception("Groq booking extraction failed")
        return None


async def decide_booking_tool(
    session: SessionState,
    user_text: str,
) -> BookingToolDecision:
    client = get_groq_client()
    if client is None:
        return heuristic_booking_tool_decision(session, user_text)

    recent_turns = format_recent_turns(session, max_turns=6)
    prompt = f"""
Decide which booking tool should handle this caller message.
Return strict JSON only.

Current state:
- booking_stage: {session.booking_stage}
- booking_date: {session.booking_date}
- booking_slot: {session.booking_slot}
- payment_status: {session.payment_status}
- has_payment_link: {bool(session.payment_link_url)}

Recent conversation turns:
{recent_turns}

User message: {user_text}

Tools:
- check_availability: when user wants to book or asks date/time availability.
- payment_link_or_resend: when user confirms slot booking or asks for payment link resend.
- check_payment_status: when user says payment done or asks payment status.
- exit_booking: when user wants to stop/cancel booking flow or switch topic.
- none: not a booking message.

Stage policy (must follow):
- If booking_stage is collecting_details, prefer check_availability unless user explicitly exits.
- If booking_stage is offer_pending and user confirms/affirms, choose payment_link_or_resend.
- If booking_stage is offer_pending and user gives new date/time preference, choose check_availability.
- If booking_stage is awaiting_payment and user says paid/status, choose check_payment_status.
- If booking_stage is awaiting_payment and user asks link again, choose payment_link_or_resend.
- Do not output none while booking_stage != idle unless message is clearly off-topic and user wants to leave booking.

Schema:
{{
  "tool": "check_availability" | "payment_link_or_resend" | "check_payment_status" | "exit_booking" | "none",
  "reason": "short reason",
  "confidence": number between 0 and 1,
  "should_exit": true | false
}}
"""
    try:
        completion = await client.chat.completions.create(
            model=settings.groq_model,
            messages=[
                {"role": "system", "content": "You are a strict JSON booking tool router. Output valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            max_tokens=220,
            top_p=1.0,
            stream=False,
        )
        content = completion.choices[0].message.content if completion.choices else "{}"
        text = cleanup_json_text(content or "{}")
        payload = parse_json_object(text)
        normalized = normalize_booking_tool_payload(payload, session)
        return BookingToolDecision.model_validate(normalized)
    except Exception:
        logger.exception("Groq booking tool routing failed")
        return heuristic_booking_tool_decision(session, user_text)


async def generate_booking_response(
    session: SessionState,
    user_text: str,
    tool_used: str,
    action_summary: str,
) -> str:
    client = get_groq_client()
    if client is None:
        return action_summary

    recent_turns = format_recent_turns(session, max_turns=6)
    prompt = f"""
Generate one short phone-call response for the caller after booking action execution.
Keep max 2 sentences. Match caller language style from the user message.
Do not invent success/failure beyond given action summary.

State:
- booking_stage: {session.booking_stage}
- booking_date: {session.booking_date}
- booking_slot: {session.booking_slot}
- payment_status: {session.payment_status}
- payment_link_available: {bool(session.payment_link_url)}
- tool_used: {tool_used}

Recent conversation turns:
{recent_turns}

User message: {user_text}
Action summary (source of truth): {action_summary}

Response policy:
- If booking_stage is collecting_details, ask only for missing booking detail(s), do not claim booking done.
- If booking_stage is offer_pending, ask for confirmation to proceed with booking/payment link.
- If booking_stage is awaiting_payment, mention payment pending/check status only. Do not claim a separate clinic SMS unless action summary says Twilio was used.
- If booking_stage is confirmed, then and only then say booking confirmed.
- Never speak proactively without a new user message.
- If action summary says Razorpay sent or will send SMS: say payment link aapke number par Razorpay SMS se aayega, pay karke yahan confirm boliye. Do not imply we also sent a duplicate message from Twilio.
- If action summary says Twilio SMS was sent, you may say SMS mil gayi hogi.
- If caller says payment is done, acknowledge you are checking payment status (Razorpay) now.
"""
    try:
        completion = await client.chat.completions.create(
            model=settings.groq_model,
            messages=[
                {"role": "system", "content": "You are a concise clinic call assistant. Follow system state strictly."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
            max_tokens=120,
            top_p=0.9,
            stream=False,
        )
        content = completion.choices[0].message.content if completion.choices else ""
        response = (content or "").strip()
        return response or action_summary
    except Exception:
        logger.exception("Groq booking response generation failed")
        return action_summary


def heuristic_decision(user_text: str) -> AgentDecision:
    text = user_text.lower()
    if any(word in text for word in ["payment", "bill", "invoice", "refund", "charge", "fees"]):
        return AgentDecision(
            agent="billing",
            reason="Billing keywords detected",
            language=detect_language(text),
            should_use_rag=False,
            summary=user_text[:120],
        )
    if any(word in text for word in ["emergency", "urgent", "bleeding", "chest pain", "severe", "immediately"]):
        return AgentDecision(
            agent="urgent",
            reason="Urgency keywords detected",
            language=detect_language(text),
            should_use_rag=False,
            summary=user_text[:120],
        )
    return AgentDecision(
        agent="reception",
        reason="Default clinic support route",
        language=detect_language(text),
        should_use_rag=True,
        summary=user_text[:120],
    )


def detect_language(text: str) -> str:
    hindi_markers = {"hai", "haan", "nahi", "kaise", "madad", "doctor", "clinic", "kal", "aaj"}
    if any(token in text for token in hindi_markers):
        return "hinglish"
    return "english"


def format_recent_turns(session: SessionState, max_turns: int = 6) -> str:
    if not session.turns:
        return "None"
    relevant = session.turns[-max_turns:]
    lines = [f"{turn.role}: {turn.text}" for turn in relevant]
    return "\n".join(lines)


def heuristic_booking_tool_decision(session: SessionState, user_text: str) -> BookingToolDecision:
    text = user_text.lower()
    if any(token in text for token in ["cancel", "stop booking", "don't book", "dont book", "mat karo", "बंद", "कैंसल"]):
        return BookingToolDecision(tool="exit_booking", reason="Cancel intent", confidence=0.95, should_exit=True)
    if any(token in text for token in ["payment done", "paid", "ho gaya", "kar diya", "भुगतान"]):
        return BookingToolDecision(tool="check_payment_status", reason="Payment confirmation intent", confidence=0.9)
    if any(token in text for token in ["payment link", "link resend", "resend", "link bhejo", "पेमेंट लिंक"]):
        return BookingToolDecision(tool="payment_link_or_resend", reason="Payment link intent", confidence=0.85)
    if any(token in text for token in ["book", "booking", "appointment", "slot", "schedule", "बुक", "अपॉइंटमेंट"]):
        return BookingToolDecision(tool="check_availability", reason="Booking intent", confidence=0.8)
    if session.booking_stage != "idle":
        return BookingToolDecision(tool="check_availability", reason="Active booking flow", confidence=0.6)
    return BookingToolDecision(tool="none", reason="Not booking related", confidence=0.4)


def heuristic_reply(agent: str, user_text: str, rag_context: list[str]) -> str:
    if agent == "billing":
        return "Main billing team ki taraf se help kar raha hoon. Aap apna payment ya bill issue thoda detail mein batayein."
    if agent == "urgent":
        return "Yeh urgent lag raha hai. Kripya turant clinic ya emergency support se connect ho jaiye, main aapki priority help arrange karta hoon."
    if rag_context:
        return f"Mere paas jo clinic information hai uske hisaab se: {rag_context[0][:180]}"
    return "Main clinic assistant hoon. Appointment, timings, doctor availability, ya general help ke liye aap pooch sakte hain."


def build_groq_messages(session: SessionState, user_text: str, context_block: str) -> list[dict[str, str]]:
    system_message = (
        f"{SYSTEM_PROMPT}\n\n"
        f"Current agent: {session.active_agent}\n"
        f"Language preference inferred by classifier: {session.language}\n"
        f"Booking stage: {session.booking_stage}\n"
        f"Payment status: {session.payment_status}\n"
        f"Knowledge base context:\n{context_block}\n\n"
        "If context is available, prefer it over assumptions."
    )

    messages: list[dict[str, str]] = [{"role": "system", "content": system_message}]
    for turn in session.turns[-8:]:
        messages.append({"role": turn.role, "content": turn.text})
    messages.append({"role": "user", "content": user_text})
    return messages


def cleanup_json_text(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`")
        if stripped.startswith("json"):
            stripped = stripped[4:].strip()
    json_candidate = extract_first_json_object(stripped)
    return json_candidate or stripped


def parse_json_object(text: str) -> dict:
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        return {}
    return {}


def normalize_agent_decision_payload(payload: dict, user_text: str) -> dict:
    agent = payload.get("agent")
    if agent not in {"reception", "billing", "urgent"}:
        agent = heuristic_decision(user_text).agent

    language = payload.get("language")
    if language not in {"english", "hindi", "hinglish"}:
        language = detect_language(user_text.lower())

    reason = payload.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        reason = "LLM classifier output normalized"

    summary = payload.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        summary = user_text[:120]

    should_use_rag = payload.get("should_use_rag")
    if not isinstance(should_use_rag, bool):
        should_use_rag = agent == "reception"

    return {
        "agent": agent,
        "reason": reason,
        "language": language,
        "should_use_rag": should_use_rag,
        "summary": summary,
    }


def normalize_booking_tool_payload(payload: dict, session: SessionState) -> dict:
    tool = payload.get("tool")
    valid_tools = {
        "check_availability",
        "payment_link_or_resend",
        "check_payment_status",
        "exit_booking",
        "none",
    }
    if tool not in valid_tools:
        tool = "check_availability" if session.booking_stage != "idle" else "none"

    reason = payload.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        reason = "LLM booking router output normalized"

    confidence = payload.get("confidence")
    if not isinstance(confidence, (float, int)):
        confidence = 0.0
    confidence = max(0.0, min(1.0, float(confidence)))

    should_exit = payload.get("should_exit")
    if not isinstance(should_exit, bool):
        should_exit = tool == "exit_booking"

    return {
        "tool": tool,
        "reason": reason,
        "confidence": confidence,
        "should_exit": should_exit,
    }


def extract_first_json_object(text: str) -> str | None:
    start = text.find("{")
    if start < 0:
        return None

    depth = 0
    in_string = False
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]

        if escaped:
            escaped = False
            continue

        if ch == "\\":
            escaped = True
            continue

        if ch == '"':
            in_string = not in_string
            continue

        if in_string:
            continue

        if ch == "{":
            depth += 1
            continue

        if ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]

    return None
