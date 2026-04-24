import asyncio

from models.intent import SessionState


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._lock = asyncio.Lock()

    async def get_or_create(self, key: str) -> SessionState:
        async with self._lock:
            session = self._sessions.get(key)
            if session is None:
                session = SessionState(call_sid=key)
                self._sessions[key] = session
            return session

    async def save(self, key: str, session: SessionState) -> None:
        async with self._lock:
            self._sessions[key] = session

    async def delete(self, key: str) -> None:
        async with self._lock:
            self._sessions.pop(key, None)


session_store = SessionStore()
