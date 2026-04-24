import hmac
import hashlib
from typing import Any

import httpx

from config import settings


def razorpay_auth() -> tuple[str, str]:
    return settings.razorpay_key_id, settings.razorpay_key_secret


async def create_payment_link(
    amount_inr: int,
    customer_phone: str,
    description: str,
) -> dict[str, Any]:
    async with httpx.AsyncClient(auth=razorpay_auth(), timeout=20.0) as client:
        response = await client.post(
            "https://api.razorpay.com/v1/payment_links",
            json={
                "amount": amount_inr * 100,
                "currency": "INR",
                "description": description,
                "customer": {"contact": customer_phone},
                "notify": {"sms": True},
            },
        )
        response.raise_for_status()
        return response.json()


async def fetch_payment_link(payment_link_id: str) -> dict[str, Any]:
    async with httpx.AsyncClient(auth=razorpay_auth(), timeout=20.0) as client:
        response = await client.get(f"https://api.razorpay.com/v1/payment_links/{payment_link_id}")
        response.raise_for_status()
        return response.json()


async def fetch_recent_payment_links(count: int = 20) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(auth=razorpay_auth(), timeout=20.0) as client:
        response = await client.get(
            "https://api.razorpay.com/v1/payment_links",
            params={"count": count},
        )
        response.raise_for_status()
        payload = response.json()
        return payload.get("items", [])


def verify_razorpay_signature(body: bytes, signature: str | None) -> bool:
    if not signature or not settings.razorpay_key_secret:
        return False
    digest = hmac.new(
        settings.razorpay_key_secret.encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(digest, signature)
