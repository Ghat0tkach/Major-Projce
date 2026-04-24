from pathlib import Path
import re

from config import settings


def load_knowledge_chunks() -> list[str]:
    docs_dir = Path(settings.chroma_persist_dir).resolve().parent / "docs"
    if not docs_dir.exists():
        return []

    chunks: list[str] = []
    for path in sorted(docs_dir.glob("**/*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:
            continue
        chunks.extend(split_text(text))
    return chunks


def split_text(text: str, chunk_size: int = 700) -> list[str]:
    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return []
    return [normalized[i : i + chunk_size] for i in range(0, len(normalized), chunk_size)]


def retrieve_context(query: str, limit: int = 3) -> list[str]:
    query_terms = tokenize(query)
    if not query_terms:
        return []

    scored: list[tuple[int, str]] = []
    for chunk in load_knowledge_chunks():
        chunk_terms = tokenize(chunk)
        score = len(query_terms & chunk_terms)
        if score > 0:
            scored.append((score, chunk))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [chunk for _, chunk in scored[:limit]]


def tokenize(text: str) -> set[str]:
    return {token for token in re.findall(r"[a-zA-Z0-9]+", text.lower()) if len(token) > 2}
