from __future__ import annotations

import re
import unicodedata
from fractions import Fraction

from .contracts import BoltTokenSpan, LexedBoltQuery, ThreadTokenKind

ZERO_WIDTH_CHARS = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff", "\u2060"})
FULLWIDTH_SYMBOL_MAP = {
    "×": "x",
    "＊": "x",
    "*": "x",
    "／": "/",
    "－": "-",
    "．": ".",
    "＂": '"',
    "“": '"',
    "”": '"',
    "　": " ",
}

METRIC_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])M(\d+(?:\.\d+)?)\s*(?:[xX]\s*(\d+(?:\.\d+)?))?(?:\s*-\s*(6[gGhH]|4[gGhH]|5[gGhH]))?(?![A-Za-z0-9_])"
)
IMPERIAL_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(UNC|UNF|UNEF)\s*(\d+(?:-\d+/\d+|\d*/\d+|\.\d+)?)\s*\"?\s*-\s*(\d+)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
GRADE_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_.])(12\.9|10\.9|8\.8|6\.8|4\.8|A4-80|A2-70|A490|A325|A307)(?![A-Za-z0-9_.])"
    r"|(?<![A-Za-z0-9_])Grade\s*(5|8)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

COATING_ALIASES = {
    "达克罗": "dacromet",
    "dacromet": "dacromet",
    "发黑": "black_oxide",
    "氧化发黑": "black_oxide",
    "电镀锌": "electro_zinc",
    "镀锌": "zinc_plated",
    "热浸镀锌": "hot_dip_galv",
    "热镀锌": "hot_dip_galv",
    "本色": "plain",
    "304": "stainless_304",
    "316": "stainless_316",
}

HEAD_ALIASES = {
    "外六角": "hex_bolt",
    "内六角": "socket_cap",
    "法兰面": "flange_hex",
    "heavy hex": "heavy_hex",
    "重型六角": "heavy_hex",
    "半牙": "partial_thread",
    "全牙": "full_thread",
}

PITCH_QUALIFIERS = {
    "细牙": "fine",
    "粗牙": "coarse",
    "fine": "fine",
    "coarse": "coarse",
}

INTENT_TERMS = {
    "降级": "downgrade_intent",
    "错代": "mismatch_intent",
    "替代": "substitute_intent",
    "高强": "high_strength",
    "高强度": "high_strength",
    "钢结构": "structural",
}

STANDARD_METRIC_COARSE_PITCH = {
    6.0: 1.0,
    8.0: 1.25,
    10.0: 1.5,
    12.0: 1.75,
    14.0: 2.0,
    16.0: 2.0,
    20.0: 2.5,
    24.0: 3.0,
}


def _compute_utf8_byte_prefix(text: str) -> list[int]:
    """Build prefix byte length table so char index i maps directly to UTF-8 byte offset."""
    offsets = [0]
    acc = 0
    for ch in text:
        acc += len(ch.encode("utf-8"))
        offsets.append(acc)
    return offsets


def _normalize_with_alignment(raw_query: str) -> tuple[str, list[int], int, int]:
    """Fold fullwidth digits/symbols and strip zero-width chars while preserving original char indices."""
    out_chars: list[str] = []
    char_map: list[int] = []
    zero_width_count = 0
    fullwidth_count = 0

    for idx, ch in enumerate(raw_query):
        if ch in ZERO_WIDTH_CHARS:
            zero_width_count += 1
            continue
        if ch in FULLWIDTH_SYMBOL_MAP:
            mapped = FULLWIDTH_SYMBOL_MAP[ch]
            if mapped != ch:
                fullwidth_count += 1
            out_chars.append(mapped)
            char_map.append(idx)
            continue
        folded = unicodedata.normalize("NFKC", ch)
        if folded != ch:
            fullwidth_count += 1
        for sub_ch in folded:
            out_chars.append(sub_ch)
            char_map.append(idx)

    return "".join(out_chars), char_map, zero_width_count, fullwidth_count


def _parse_imperial_fraction(raw_dia: str) -> float:
    if "-" in raw_dia:
        whole, frac = raw_dia.split("-", 1)
        return float(int(whole) + Fraction(frac))
    if "/" in raw_dia:
        return float(Fraction(raw_dia))
    return float(raw_dia)


class BoltThreadScanner:
    """Scanner for metric/imperial thread specs, strength grades, and CJK fastener modifiers."""

    def scan(self, raw_query: str) -> LexedBoltQuery:
        byte_prefix = _compute_utf8_byte_prefix(raw_query)
        cleaned, char_map, zw_count, fw_count = _normalize_with_alignment(raw_query)

        spans: list[BoltTokenSpan] = []
        primary_dia: float | None = None
        primary_pitch: float | None = None
        thread_system = "UNKNOWN"
        grades: list[str] = []
        coatings: list[str] = []

        def make_span(
            clean_start: int,
            clean_end: int,
            normalized: str,
            kind: ThreadTokenKind,
            meta: dict[str, object] | None = None,
        ) -> BoltTokenSpan:
            # Map cleaned string slice back to exact original char & UTF-8 byte offsets
            orig_start = char_map[clean_start]
            orig_end = char_map[clean_end - 1] + 1
            return BoltTokenSpan(
                raw_text=raw_query[orig_start:orig_end],
                normalized_token=normalized,
                kind=kind,
                char_start=orig_start,
                char_end=orig_end,
                byte_start=byte_prefix[orig_start],
                byte_end=byte_prefix[orig_end],
                metadata=dict(meta or {}),
            )

        for match in METRIC_PATTERN.finditer(cleaned):
            dia = float(match.group(1))
            pitch = float(match.group(2)) if match.group(2) else STANDARD_METRIC_COARSE_PITCH.get(dia)
            tol = match.group(3).lower() if match.group(3) else None
            norm_tok = f"M{dia:g}" + (f"x{pitch:g}" if pitch else "") + (f"-{tol}" if tol else "")
            if primary_dia is None:
                primary_dia = dia
                primary_pitch = pitch
                thread_system = "METRIC"
            spans.append(
                make_span(
                    match.start(),
                    match.end(),
                    norm_tok,
                    ThreadTokenKind.METRIC_SPEC,
                    {"diameter_mm": dia, "pitch_mm": pitch, "tolerance": tol},
                )
            )

        for match in IMPERIAL_PATTERN.finditer(cleaned):
            series = match.group(1).upper()
            dia_str = match.group(2)
            tpi = int(match.group(3))
            dia_inch = _parse_imperial_fraction(dia_str)
            dia_mm = round(dia_inch * 25.4, 4)
            pitch_mm = round(25.4 / tpi, 4)
            norm_tok = f"{series} {dia_str}-{tpi}"
            if primary_dia is None:
                primary_dia = dia_mm
                primary_pitch = pitch_mm
                thread_system = "IMPERIAL"
            elif thread_system == "METRIC":
                thread_system = "MIXED"
            spans.append(
                make_span(
                    match.start(),
                    match.end(),
                    norm_tok,
                    ThreadTokenKind.IMPERIAL_SPEC,
                    {"series": series, "diameter_inch": dia_inch, "tpi": tpi, "diameter_mm": dia_mm},
                )
            )

        for match in GRADE_PATTERN.finditer(cleaned):
            raw_grade = match.group(1) or f"Grade {match.group(2)}"
            canon_grade = raw_grade.upper() if raw_grade.lower().startswith("a") else raw_grade
            if raw_grade.lower().startswith("grade"):
                canon_grade = f"Grade {match.group(2)}"
            if canon_grade not in grades:
                grades.append(canon_grade)
            spans.append(
                make_span(
                    match.start(),
                    match.end(),
                    canon_grade,
                    ThreadTokenKind.GRADE_TOKEN,
                    {"grade": canon_grade},
                )
            )

        lowered = cleaned.lower()
        for vocab, kind, target_list in (
            (COATING_ALIASES, ThreadTokenKind.COATING_TERM, coatings),
            (HEAD_ALIASES, ThreadTokenKind.HEAD_STYLE, None),
            (PITCH_QUALIFIERS, ThreadTokenKind.PITCH_QUALIFIER, None),
            (INTENT_TERMS, ThreadTokenKind.INTENT_TERM, None),
        ):
            for key in sorted(vocab, key=len, reverse=True):
                start = 0
                while True:
                    pos = lowered.find(key.lower(), start)
                    if pos < 0:
                        break
                    end = pos + len(key)
                    norm_val = vocab[key]
                    if target_list is not None and norm_val not in target_list:
                        target_list.append(norm_val)
                    spans.append(make_span(pos, end, norm_val, kind))
                    start = end

        spans.sort(key=lambda sp: (sp.char_start, sp.char_end, sp.kind.value))
        return LexedBoltQuery(
            original_query=raw_query,
            normalized_query=" ".join(cleaned.split()),
            spans=tuple(spans),
            thread_system=thread_system,
            primary_diameter_mm=primary_dia,
            primary_pitch_mm=primary_pitch,
            detected_grades=tuple(grades),
            detected_coatings=tuple(coatings),
            zero_width_stripped=zw_count,
            fullwidth_folded=fw_count,
        )
