from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from services.booking import read_rows, write_rows
from services.payment import fetch_recent_payment_links


router = APIRouter(tags=["dashboard"])
logger = __import__("logging").getLogger("uvicorn.error")

ROOT_DIR = Path(__file__).resolve().parents[1]
INDEX_HTML_PATH = ROOT_DIR / "index.html"
CLINIC_CONTEXT_PATH = ROOT_DIR / "knowledge_base" / "docs" / "clinic.txt"


class ClinicContextPayload(BaseModel):
    text: str


class BookingUpdatePayload(BaseModel):
    appointment_date: str | None = None
    slot: str | None = None
    status: str | None = None


@router.get("/")
async def serve_dashboard() -> FileResponse:
    return FileResponse(INDEX_HTML_PATH)


@router.get("/api/clinic-context")
async def get_clinic_context() -> dict[str, str]:
    if not CLINIC_CONTEXT_PATH.exists():
        CLINIC_CONTEXT_PATH.parent.mkdir(parents=True, exist_ok=True)
        CLINIC_CONTEXT_PATH.write_text("", encoding="utf-8")
    return {"text": CLINIC_CONTEXT_PATH.read_text(encoding="utf-8")}


@router.put("/api/clinic-context")
async def update_clinic_context(payload: ClinicContextPayload) -> dict[str, str]:
    CLINIC_CONTEXT_PATH.parent.mkdir(parents=True, exist_ok=True)
    CLINIC_CONTEXT_PATH.write_text(payload.text, encoding="utf-8")
    return {"status": "ok"}


@router.get("/api/bookings")
async def list_bookings() -> dict[str, list[dict[str, str]]]:
    rows = read_rows()
    rows.sort(key=lambda row: row.get("created_at", ""), reverse=True)
    return {"items": rows}


@router.patch("/api/bookings/{booking_id}")
async def update_booking(booking_id: str, payload: BookingUpdatePayload) -> dict[str, str]:
    rows = read_rows()
    updated = False
    for row in rows:
        if row.get("booking_id") != booking_id:
            continue
        if payload.appointment_date is not None:
            row["appointment_date"] = payload.appointment_date
        if payload.slot is not None:
            row["slot"] = payload.slot
        if payload.status is not None:
            row["status"] = payload.status
        updated = True
        break
    if not updated:
        raise HTTPException(status_code=404, detail="Booking not found")
    write_rows(rows)
    return {"status": "ok"}


@router.get("/api/transactions/recent")
async def list_recent_transactions(count: int = 10, force: bool = False) -> dict[str, Any]:
    safe_count = min(max(count, 1), 100)
    try:
        payment_links = await fetch_recent_payment_links(safe_count)
        items = [normalize_payment_link_row(entity) for entity in payment_links]
        return {"items": items, "source": "live", "forced": force}
    except httpx.HTTPStatusError as exc:
        # Razorpay may throttle list APIs (429). Fallback to local booking-linked payment rows.
        logger.warning(
            "Razorpay recent transactions failed status=%s, using local fallback",
            exc.response.status_code if exc.response is not None else "unknown",
        )
        return {
            "items": build_local_transaction_fallback(safe_count),
            "source": "fallback",
            "forced": force,
            "warning": "Razorpay rate limited (429), showing local transaction history.",
        }
    except Exception:
        logger.exception("Recent transactions endpoint failed, using local fallback")
        return {
            "items": build_local_transaction_fallback(safe_count),
            "source": "fallback",
            "forced": force,
            "warning": "Live transactions unavailable, showing local transaction history.",
        }


def normalize_payment_link_row(entity: dict[str, Any]) -> dict[str, Any]:
    created_ts = entity.get("created_at")
    created_at = ""
    if isinstance(created_ts, int):
        created_at = datetime.utcfromtimestamp(created_ts).isoformat()
    return {
        "id": entity.get("id", ""),
        "amount_inr": (entity.get("amount", 0) or 0) / 100,
        "status": entity.get("status", ""),
        "customer_contact": entity.get("customer", {}).get("contact", ""),
        "short_url": entity.get("short_url", ""),
        "created_at": created_at,
    }


def build_local_transaction_fallback(limit: int) -> list[dict[str, Any]]:
    rows = read_rows()
    rows.sort(key=lambda row: row.get("created_at", ""), reverse=True)
    items: list[dict[str, Any]] = []
    for row in rows:
        payment_link_id = row.get("payment_link_id", "")
        payment_link_url = row.get("payment_link_url", "")
        if not payment_link_id and not payment_link_url:
            continue
        items.append(
            {
                "id": payment_link_id or row.get("booking_id", ""),
                "amount_inr": 0,
                "status": row.get("status", ""),
                "customer_contact": row.get("caller_phone", ""),
                "short_url": payment_link_url,
                "created_at": row.get("created_at", ""),
            }
        )
        if len(items) >= limit:
            break
    return items
