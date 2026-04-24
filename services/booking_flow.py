import re
import logging
from datetime import date

from models.intent import SessionState
from config import settings
from services.booking import (
    attach_payment_link,
    create_pending_booking,
    daily_slots,
    extract_requested_slot,
    find_first_available_slot,
    find_first_available_slot_for_date,
    has_requested_date,
    mark_booking_paid,
    parse_requested_date,
)
from services.llm import decide_booking_tool, extract_booking_entities, generate_booking_response
from services.messaging import send_payment_link_message
from services.payment import create_payment_link, fetch_payment_link

logger = logging.getLogger("uvicorn.error")


async def handle_booking_turn(session: SessionState, transcript: str) -> list[str] | None:
    extraction = await extract_booking_entities(transcript, daily_slots())
    tool_decision = await decide_booking_tool(session, transcript)
    tool = tool_decision.tool
    session.booking_trace = {
        "tool": tool,
        "reason": tool_decision.reason,
        "confidence": tool_decision.confidence,
        "should_exit": tool_decision.should_exit,
        "action_summary": None,
    }
    if tool == "none" and session.booking_stage == "idle":
        session.booking_trace = None
        return None

    tool = enforce_booking_stage_tool(session, transcript, tool)
    if session.booking_trace is not None:
        session.booking_trace["tool"] = tool

    if tool == "exit_booking" or tool_decision.should_exit:
        clear_booking_state(session)
        action_summary = "Booking flow cancel ho gaya. Aap normal query pooch sakte hain."
        if session.booking_trace is not None:
            session.booking_trace["action_summary"] = action_summary
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="exit_booking",
            action_summary=action_summary,
        )
        return [response]

    if tool == "check_payment_status":
        return await execute_check_payment_status(session, transcript)

    if tool == "payment_link_or_resend":
        return await execute_payment_link_or_resend(session, transcript)

    # Default booking tool path.
    return await execute_check_availability(session, transcript, extraction)


async def execute_check_availability(session: SessionState, transcript: str, extraction: object) -> list[str]:
    preferred_slot = get_preferred_slot(extraction, transcript)

    # In collecting_details, users often provide only the missing piece (for example time-only).
    # Reuse stored date context instead of resetting the flow.
    if session.booking_stage == "collecting_details" and session.booking_date and preferred_slot:
        available = find_first_available_slot_for_date(session.booking_date, preferred_slot)
        if available is None:
            action_summary = (
                f"{session.booking_date} ke liye requested time unavailable hai. "
                "Caller se alternate time poochna hai."
            )
            update_booking_trace(session, action_summary)
            response = await generate_booking_response(
                session=session,
                user_text=transcript,
                tool_used="check_availability",
                action_summary=action_summary,
            )
            return [response]
        appointment_date, slot = available
        session.booking_stage = "offer_pending"
        session.booking_date = appointment_date
        session.booking_slot = slot
        action_summary = (
            f"Available slot found using saved date context: {appointment_date} at {slot}. "
            "Caller se booking confirmation maangni hai."
        )
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="check_availability",
            action_summary=action_summary,
        )
        return [response]

    if session.booking_stage == "offer_pending" and not should_collect_time_details(transcript, extraction):
        action_summary = (
            f"Current offered slot is {session.booking_date} at {session.booking_slot}. "
            "Caller se clear confirmation ya alternate date/time maangni hai."
        )
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="check_availability",
            action_summary=action_summary,
        )
        return [response]

    structured_response = await maybe_offer_slot_from_extraction(session, extraction, transcript)
    if structured_response is not None:
        return structured_response

    if not has_requested_date(transcript):
        session.booking_stage = "collecting_details"
        session.booking_slot = None
        if session.booking_date:
            action_summary = (
                f"Date context already available as {session.booking_date}, but preferred time missing hai. "
                "Caller se exact time poochna hai."
            )
        else:
            session.booking_date = None
            action_summary = "Date aur time missing hai. Caller se preferred date aur time poochna hai."
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="check_availability",
            action_summary=action_summary,
        )
        return [response]

    if should_collect_time_details(transcript, extraction):
        session.booking_stage = "collecting_details"
        if has_requested_date(transcript):
            # Persist date context so next time-only turn can progress.
            session.booking_date = parse_requested_date(transcript)
        action_summary = "Date mil gayi hai lekin preferred time missing hai. Caller se exact time poochna hai."
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="check_availability",
            action_summary=action_summary,
        )
        return [response]

    available = find_first_available_slot(transcript)
    if available is None:
        session.booking_stage = "collecting_details"
        action_summary = "Requested date ke liye koi slot available nahi hai. Alternative date offer karein."
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="check_availability",
            action_summary=action_summary,
        )
        return [response]

    appointment_date, slot = available
    session.booking_stage = "offer_pending"
    session.booking_date = appointment_date
    session.booking_slot = slot
    action_summary = f"Available slot found: {appointment_date} at {slot}. Caller se booking confirmation maangni hai."
    update_booking_trace(session, action_summary)
    response = await generate_booking_response(
        session=session,
        user_text=transcript,
        tool_used="check_availability",
        action_summary=action_summary,
    )
    return [response]


async def maybe_offer_slot_from_extraction(
    session: SessionState,
    extraction: object,
    user_text: str,
) -> list[str] | None:
    if extraction is None:
        return None
    date_iso = getattr(extraction, "date_iso", None)
    if not date_iso:
        return None
    try:
        parsed_date = date.fromisoformat(date_iso)
    except ValueError:
        return None
    appointment_date = parsed_date.isoformat()
    preferred_slot = getattr(extraction, "preferred_slot", None)
    if not preferred_slot:
        session.booking_stage = "collecting_details"
        session.booking_date = appointment_date
        session.booking_slot = None
        action_summary = (
            f"Date identified as {appointment_date}, but preferred time is missing. "
            "Caller se exact time poochna hai."
        )
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=user_text,
            tool_used="check_availability",
            action_summary=action_summary,
        )
        return [response]

    available = find_first_available_slot_for_date(appointment_date, preferred_slot)
    if available is None:
        session.booking_stage = "collecting_details"
        action_summary = "Extracted date ke liye slot unavailable hai. Alternative date poochni hai."
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=user_text,
            tool_used="check_availability",
            action_summary=action_summary,
        )
        return [response]
    final_date, final_slot = available
    session.booking_stage = "offer_pending"
    session.booking_date = final_date
    session.booking_slot = final_slot
    action_summary = f"Available slot found from extracted date: {final_date} at {final_slot}. Caller se confirmation lein."
    update_booking_trace(session, action_summary)
    response = await generate_booking_response(
        session=session,
        user_text=user_text,
        tool_used="check_availability",
        action_summary=action_summary,
    )
    return [response]


async def execute_payment_link_or_resend(session: SessionState, transcript: str) -> list[str]:
    if session.booking_stage == "awaiting_payment":
        if session.payment_link_url:
            if settings.twilio_payment_link_sms_enabled:
                sms_sent = False
                try:
                    send_payment_link_message(
                        session.caller_phone or "",
                        session.payment_link_url,
                        session.booking_slot or "",
                        session.booking_date or "",
                    )
                    sms_sent = True
                except Exception:
                    logger.exception(
                        "Payment link resend failed call_sid=%s payment_link_id=%s",
                        session.call_sid,
                        session.payment_link_id,
                    )
                if sms_sent:
                    action_summary = "Twilio se payment link resend ho gaya. Caller ko payment complete karke confirm karna hai."
                else:
                    action_summary = (
                        "Payment link URL available hai, lekin Twilio resend fail hua. "
                        "Razorpay SMS ya saved link se try karein; payment ke baad confirm karein."
                    )
            else:
                action_summary = (
                    "Payment link pehle se active hai. Razorpay aapke number par link SMS bhej chuka hai ya bhejega. "
                    "Clinic alag se duplicate SMS nahi bhej raha. SMS se pay karke yahan payment ke baad confirm karein."
                )
            update_booking_trace(session, action_summary)
            response = await generate_booking_response(
                session=session,
                user_text=transcript,
                tool_used="payment_link_or_resend",
                action_summary=action_summary,
            )
            return [response]
        action_summary = "Payment pending hai but payment link missing hai. Naya payment link generate karna hoga."
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="payment_link_or_resend",
            action_summary=action_summary,
        )
        return [response]
    return await reserve_slot_and_send_payment(session, transcript)


async def reserve_slot_and_send_payment(session: SessionState, transcript: str) -> list[str]:
    if not session.booking_date or not session.booking_slot or not session.caller_phone:
        session.booking_stage = "idle"
        action_summary = "Booking details incomplete hain. Caller se date/time dobara lena hai."
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="payment_link_or_resend",
            action_summary=action_summary,
        )
        return [response]

    try:
        booking = create_pending_booking(session.booking_date, session.booking_slot, session.caller_phone)
        payment_link = await create_payment_link(
            amount_inr=settings.appointment_fee_inr,
            customer_phone=session.caller_phone,
            description=f"Clinic appointment for {session.booking_date} at {session.booking_slot}",
        )

        payment_link_id = payment_link.get("id", "")
        payment_link_url = payment_link.get("short_url") or ""
        attach_payment_link(booking.booking_id, payment_link_id, payment_link_url)

        session.booking_stage = "awaiting_payment"
        session.booking_id = booking.booking_id
        session.payment_link_id = payment_link_id
        session.payment_link_url = payment_link_url
        session.payment_status = "pending"

        sms_sent = False
        if payment_link_url and settings.twilio_payment_link_sms_enabled:
            try:
                send_payment_link_message(
                    session.caller_phone, payment_link_url, session.booking_slot, session.booking_date
                )
                sms_sent = True
            except Exception:
                logger.exception(
                    "Payment link message send failed call_sid=%s booking_id=%s payment_link_id=%s",
                    session.call_sid,
                    session.booking_id,
                    session.payment_link_id,
                )

        if payment_link_url and not settings.twilio_payment_link_sms_enabled:
            action_summary = (
                f"Slot hold: {session.booking_date} {session.booking_slot}. "
                "Razorpay payment link create ho gaya; customer ko SMS notify Razorpay bhejega. "
                "Clinic Twilio se duplicate SMS nahi. Payment complete ke baad call par confirm karein."
            )
        elif sms_sent:
            action_summary = (
                f"Slot hold ho gaya: {session.booking_date} {session.booking_slot}. "
                "Payment link + Twilio SMS bhej diya."
            )
        elif payment_link_url:
            action_summary = (
                f"Slot hold ho gaya: {session.booking_date} {session.booking_slot}. "
                "Razorpay link ready hai, lekin Twilio SMS fail hua. Razorpay SMS check karein."
            )
        else:
            action_summary = (
                "Slot hold ho gaya hai, lekin payment link URL receive nahi hua. "
                "Caller se retry ke liye bolna hai."
            )
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="payment_link_or_resend",
            action_summary=action_summary,
        )
        return [response]
    except Exception as exc:
        logger.exception(
            "Payment link generation failed call_sid=%s booking_date=%s booking_slot=%s",
            session.call_sid,
            session.booking_date,
            session.booking_slot,
        )
        session.payment_status = "failed"
        # Keep user in offer_pending so they can confirm again.
        session.booking_stage = "offer_pending"
        action_summary = (
            "Booking intent confirmed hai lekin payment link generation failed. "
            f"Error: {str(exc)[:180]}"
        )
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="payment_link_or_resend",
            action_summary=action_summary,
        )
        return [response]


async def execute_check_payment_status(session: SessionState, transcript: str) -> list[str]:
    return await confirm_payment_and_booking(session, transcript)


async def confirm_payment_and_booking(session: SessionState, transcript: str) -> list[str]:
    if not session.payment_link_id:
        action_summary = "Payment link details missing hain. Booking flow ko fresh details ke saath restart karna hai."
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="check_payment_status",
            action_summary=action_summary,
        )
        return [response]

    payment_link = await fetch_payment_link(session.payment_link_id)
    payment_status = payment_link.get("status", "")
    session.payment_status = payment_status

    if payment_status == "paid":
        session.booking_stage = "confirmed"
        if session.payment_link_id:
            mark_booking_paid(session.payment_link_id)
        action_summary = f"Payment confirmed. Booking confirmed for {session.booking_date} at {session.booking_slot}."
        update_booking_trace(session, action_summary)
        response = await generate_booking_response(
            session=session,
            user_text=transcript,
            tool_used="check_payment_status",
            action_summary=action_summary,
        )
        return [response]

    action_summary = "Payment अभी pending hai. Caller ko payment complete hone ke baad phir status check karne bolna hai."
    update_booking_trace(session, action_summary)
    response = await generate_booking_response(
        session=session,
        user_text=transcript,
        tool_used="check_payment_status",
        action_summary=action_summary,
    )
    return [response]


def extract_possible_time_hint(normalized: str) -> bool:
    return re.search(r"\b\d{1,2}(:\d{2})?\s*(am|pm)?\b", normalized) is not None or "शाम" in normalized or "सुबह" in normalized


def clear_booking_state(session: SessionState) -> None:
    session.booking_stage = "idle"
    session.booking_date = None
    session.booking_slot = None
    session.booking_id = None
    session.payment_link_id = None
    session.payment_link_url = None
    session.payment_status = "none"
    session.booking_trace = None


def update_booking_trace(session: SessionState, action_summary: str) -> None:
    if session.booking_trace is None:
        session.booking_trace = {"action_summary": action_summary}
        return
    session.booking_trace["action_summary"] = action_summary


def should_collect_time_details(transcript: str, extraction: object) -> bool:
    if not has_requested_date(transcript):
        return False

    extracted_slot = getattr(extraction, "preferred_slot", None) if extraction is not None else None
    if extracted_slot:
        return False

    missing_fields = set(getattr(extraction, "missing_fields", []) or [])
    if "time" in missing_fields:
        return True

    return extract_requested_slot(transcript) is None


def get_preferred_slot(extraction: object, transcript: str) -> str | None:
    extracted_slot = getattr(extraction, "preferred_slot", None) if extraction is not None else None
    if extracted_slot:
        return extracted_slot
    return extract_requested_slot(transcript)


def enforce_booking_stage_tool(session: SessionState, transcript: str, tool: str) -> str:
    lowered = transcript.lower()
    if is_payment_done_intent(lowered, transcript):
        return "check_payment_status"
    if session.booking_stage == "awaiting_payment":
        if "link" in lowered or "payment link" in lowered or "पेमेंट लिंक" in transcript:
            return "payment_link_or_resend"
        if tool in {"none", "check_availability"}:
            return "check_payment_status"
    if session.booking_stage == "offer_pending":
        if session.payment_status == "failed" and is_affirmative(lowered):
            return "payment_link_or_resend"
    return tool


def is_affirmative(lowered: str) -> bool:
    affirm_tokens = (
        "theek hai",
        "thik hai",
        "ठीक है",
        "haan",
        "हाँ",
        "हां",
        "kar do",
        "कर दो",
        "confirm",
        "yes",
        "ok",
        "okay",
    )
    return any(token in lowered for token in affirm_tokens)


def is_payment_done_intent(lowered: str, transcript: str) -> bool:
    tokens = (
        "payment done",
        "paid",
        "ho gaya",
        "kar diya",
        "payment kar diya",
        "payment ho gaya",
        "पेमेंट हो गया",
        "पेमेंट कर दिया",
        "भुगतान हो गया",
    )
    return any(token in lowered for token in tokens) or "पेमेंट" in transcript and "हो गया" in transcript


