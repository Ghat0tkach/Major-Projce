import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from config import settings

_interaction_log_lock = asyncio.Lock()


async def log_interaction(event: str, call_sid: str | None, payload: dict[str, Any]) -> None:
    try:
        path = Path(settings.interaction_log_path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp_utc": datetime.utcnow().isoformat(),
            "event": event,
            "call_sid": call_sid,
            "payload": payload,
        }
        line = json.dumps(record, ensure_ascii=False)
        async with _interaction_log_lock:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    except Exception:
        return
