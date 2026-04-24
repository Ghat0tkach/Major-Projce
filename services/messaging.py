import logging

from twilio.rest import Client

from config import settings


logger = logging.getLogger("uvicorn.error")


def send_payment_link_message(phone_number: str, payment_link_url: str, slot: str, appointment_date: str) -> None:
    if not settings.twilio_account_sid or not settings.twilio_auth_token or not settings.twilio_phone_number:
        logger.warning("Twilio messaging is not configured; skipping payment link SMS")
        return

    client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
    client.messages.create(
        from_=settings.twilio_phone_number,
        to=phone_number,
        body=(
            f"Clinic appointment payment link: {payment_link_url}\n"
            f"Date: {appointment_date}\n"
            f"Slot: {slot}\n"
            "Payment hone ke baad humein call par batayein."
        ),
    )
