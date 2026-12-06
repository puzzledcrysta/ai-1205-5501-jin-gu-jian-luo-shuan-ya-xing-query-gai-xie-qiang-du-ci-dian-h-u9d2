from __future__ import annotations

from .contracts import LexedBoltQuery
from .pitch_scanner import ZERO_WIDTH_CHARS, BoltThreadScanner


class ThreadPitchLexerService:
    """Public service facade for fastener thread pitch & CJK offset lexing."""

    def __init__(self) -> None:
        self._scanner = BoltThreadScanner()

    def tokenize(self, raw_query: str) -> LexedBoltQuery:
        if not isinstance(raw_query, str):
            raise ValueError("Query string must be a text value")
        stripped = "".join(ch for ch in raw_query if ch not in ZERO_WIDTH_CHARS).strip()
        if not stripped:
            raise ValueError("Query string must be a non-empty text value")
        return self._scanner.scan(raw_query)

    def extract_utf8_slice(self, raw_query: str, byte_start: int, byte_end: int) -> str:
        encoded = raw_query.encode("utf-8")
        return encoded[byte_start:byte_end].decode("utf-8")
