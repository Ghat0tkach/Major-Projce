from fastapi import APIRouter, Header, HTTPException, Request

from services.booking import mark_booking_paid
from services.payment import verify_razorpay_signature


router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/razorpay")
async def razorpay_webhook(
    request: Request,
    x_razorpay_signature: str | None = Header(default=None),
) -> dict[str, str]:
    body = await request.body()
    if not verify_razorpay_signature(body, x_razorpay_signature):
        raise HTTPException(status_code=401, detail="Invalid Razorpay signature")

    payload = await request.json()
    event = payload.get("event")
    if event != "payment_link.paid":
        return {"status": "ignored"}

    payment_link = payload.get("payload", {}).get("payment_link", {}).get("entity", {})
    payment_link_id = payment_link.get("id")
    if payment_link_id:
        mark_booking_paid(payment_link_id)

    return {"status": "ok"}
