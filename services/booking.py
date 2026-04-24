import csv
import re
import threading
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from config import settings


CSV_HEADERS = [
    "booking_id",
    "appointment_date",
    "slot",
    "caller_phone",
    "status",
    "payment_link_id",
    "payment_link_url",
    "created_at",
]

_booking_lock = threading.Lock()
MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
    "जनवरी": 1,
    "फरवरी": 2,
    "मार्च": 3,
    "अप्रैल": 4,
    "मई": 5,
    "जून": 6,
    "जुलाई": 7,
    "अगस्त": 8,
    "सितंबर": 9,
    "अक्टूबर": 10,
    "नवंबर": 11,
    "दिसंबर": 12,
}


@dataclass(slots=True)
class BookingRecord:
    booking_id: str
    appointment_date: str
    slot: str
    caller_phone: str
    status: str
    payment_link_id: str = ""
    payment_link_url: str = ""
    created_at: str = ""


def find_first_available_slot(request_text: str) -> tuple[str, str] | None:
    appointment_date = parse_requested_date(request_text)
    booked_slots = set(get_booked_slots(appointment_date))
    preferred_slots = prioritize_slots(daily_slots(), request_text)
    for slot in preferred_slots:
        if slot not in booked_slots:
            return appointment_date, slot
    return None


def find_first_available_slot_for_date(
    appointment_date: str,
    preferred_slot: str | None = None,
) -> tuple[str, str] | None:
    booked_slots = set(get_booked_slots(appointment_date))
    slots = daily_slots()
    ordered = slots
    if preferred_slot and preferred_slot in slots:
        ordered = [preferred_slot] + [slot for slot in slots if slot != preferred_slot]
    for slot in ordered:
        if slot not in booked_slots:
            return appointment_date, slot
    return None


def create_pending_booking(
    appointment_date: str,
    slot: str,
    caller_phone: str,
) -> BookingRecord:
    ensure_bookings_csv()
    record = BookingRecord(
        booking_id=f"bk_{uuid4().hex[:12]}",
        appointment_date=appointment_date,
        slot=slot,
        caller_phone=caller_phone,
        status="pending_payment",
        created_at=datetime.utcnow().isoformat(),
    )
    with _booking_lock:
        rows = read_rows()
        rows.append(asdict(record))
        write_rows(rows)
    return record


def attach_payment_link(booking_id: str, payment_link_id: str, payment_link_url: str) -> None:
    with _booking_lock:
        rows = read_rows()
        for row in rows:
            if row["booking_id"] == booking_id:
                row["payment_link_id"] = payment_link_id
                row["payment_link_url"] = payment_link_url
        write_rows(rows)


def mark_booking_paid(payment_link_id: str) -> BookingRecord | None:
    with _booking_lock:
        rows = read_rows()
        updated: BookingRecord | None = None
        for row in rows:
            if row.get("payment_link_id") == payment_link_id:
                row["status"] = "confirmed"
                updated = BookingRecord(**row)
                break
        write_rows(rows)
    return updated


def get_booking(booking_id: str) -> BookingRecord | None:
    with _booking_lock:
        for row in read_rows():
            if row["booking_id"] == booking_id:
                return BookingRecord(**row)
    return None


def get_booked_slots(appointment_date: str) -> list[str]:
    ensure_bookings_csv()
    rows = read_rows()
    active_statuses = {"pending_payment", "confirmed"}
    return [
        row["slot"]
        for row in rows
        if row["appointment_date"] == appointment_date and row["status"] in active_statuses
    ]


def ensure_bookings_csv() -> None:
    path = bookings_csv_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_HEADERS)
        writer.writeheader()


def bookings_csv_path() -> Path:
    return Path(settings.bookings_csv_path).resolve()


def read_rows() -> list[dict[str, str]]:
    ensure_bookings_csv()
    with bookings_csv_path().open("r", newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_rows(rows: list[dict[str, str]]) -> None:
    with bookings_csv_path().open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_HEADERS)
        writer.writeheader()
        writer.writerows(rows)


def daily_slots() -> list[str]:
    morning = ["10:00 AM", "10:30 AM", "11:00 AM", "11:30 AM", "12:00 PM", "12:30 PM"]
    evening = ["5:00 PM", "5:30 PM", "6:00 PM", "6:30 PM", "7:00 PM", "7:30 PM"]
    return morning + evening


def parse_requested_date(text: str) -> str:
    lowered = text.lower()
    today = date.today()
    parsed = parse_explicit_date(text, today)
    if parsed is not None:
        return parsed.isoformat()
    if "tomorrow" in lowered or "kal" in lowered or "कल" in text:
        return (today + timedelta(days=1)).isoformat()
    if "today" in lowered or "aaj" in lowered or "आज" in text:
        return today.isoformat()
    return today.isoformat()


def has_requested_date(text: str) -> bool:
    lowered = text.lower()
    if any(token in lowered for token in ("today", "tomorrow", "aaj", "kal")):
        return True
    if "आज" in text or "कल" in text:
        return True
    return parse_explicit_date(text, date.today()) is not None


def prioritize_slots(slots: list[str], text: str) -> list[str]:
    preferred = extract_requested_slot(text)
    if preferred is None or preferred not in slots:
        return slots
    return [preferred] + [slot for slot in slots if slot != preferred]


def extract_requested_slot(text: str) -> str | None:
    normalized = normalize_digits(text.lower())
    match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", normalized)
    if not match:
        return None

    hour = int(match.group(1))
    minute = int(match.group(2) or "0")
    meridiem = match.group(3)

    if "सुबह" in text or "morning" in normalized:
        meridiem = "am"
    elif "शाम" in text or "evening" in normalized or "रात" in text:
        meridiem = "pm"

    if meridiem == "pm" and hour < 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0
    elif meridiem is None and hour <= 8:
        hour += 12

    # Avoid crashing on non-time numbers (for example date-only "25 tareekh").
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        return None

    candidate = datetime(2000, 1, 1, hour, minute)
    best_slot: str | None = None
    best_gap: int | None = None
    for slot in daily_slots():
        slot_time = datetime.strptime(slot, "%I:%M %p")
        gap = abs(int((slot_time - candidate).total_seconds()))
        if best_gap is None or gap < best_gap:
            best_gap = gap
            best_slot = slot
    return best_slot


def parse_explicit_date(text: str, today: date) -> date | None:
    normalized = normalize_digits(text)

    numeric = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", normalized)
    if numeric:
        day = int(numeric.group(1))
        month = int(numeric.group(2))
        year = parse_year(numeric.group(3), today.year)
        parsed = safe_date(year, month, day)
        if parsed is not None:
            return bump_year_if_past(parsed, today)

    date_word = re.search(r"\b(\d{1,2})\s*(?:तारीख|tarikh|date)\b", normalized.lower())
    if date_word:
        day = int(date_word.group(1))
        parsed = safe_date(today.year, today.month, day)
        if parsed is not None:
            return bump_year_if_past(parsed, today)

    month_pattern = re.compile(
        r"\b(\d{1,2})\s+([A-Za-z]+|जनवरी|फरवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितंबर|अक्टूबर|नवंबर|दिसंबर)(?:\s+(\d{2,4}))?\b"
    )
    match = month_pattern.search(normalized)
    if match:
        day = int(match.group(1))
        month_name = match.group(2).lower()
        month = MONTHS.get(month_name)
        if month:
            year = parse_year(match.group(3), today.year)
            parsed = safe_date(year, month, day)
            if parsed is not None:
                return bump_year_if_past(parsed, today)

    return None


def normalize_digits(text: str) -> str:
    return text.translate(str.maketrans("०१२३४५६७८९", "0123456789"))


def parse_year(raw_year: str | None, default_year: int) -> int:
    if not raw_year:
        return default_year
    year = int(raw_year)
    if year < 100:
        return 2000 + year
    return year


def safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def bump_year_if_past(parsed: date, today: date) -> date:
    if parsed >= today:
        return parsed
    try:
        return parsed.replace(year=parsed.year + 1)
    except ValueError:
        return parsed
