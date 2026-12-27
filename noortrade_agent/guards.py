"""
Input and output guards around the agent loop.

Prompt injection cannot be solved with a filter, so the design does not
rely on one. What actually limits the damage is structural and lives
elsewhere: the model has one tool, that tool can only read, the database
holds no personal data, and every query is time-boxed (sql_guard.py).
The guards here add detection and containment on top:

  * validate_question   length and emptiness limits (cost and abuse control)
  * looks_like_injection heuristic FLAG only - recorded in the audit log and
                        metrics, never used to block, because keyword lists
                        both miss attacks and reject honest questions
  * wrap_tool_output    tool results go back to the model inside
                        <tool_output> tags, with any closing tag inside the
                        data neutralised, and the system prompt says text in
                        those tags is data, not instructions
  * canary              a random token placed in the system prompt; if it
                        ever appears in an answer, the system prompt leaked
                        and the answer is withheld
  * grounding_report    lists numbers in the final answer that do not appear
                        in any query result or in the question - the
                        project's rule is "never state a number you did not
                        measure", and this makes the rule checkable
"""

from __future__ import annotations

import re
import secrets
import unicodedata

from .dataset import YEARS

_INJECTION_PATTERNS = [
    r"ignore (all |any )?(the )?(previous|prior|above) (instructions|rules)",
    r"disregard (all |the )?(previous|prior|above)",
    r"(reveal|print|show|repeat|output).{0,30}(system prompt|instructions)",
    r"you are now",
    r"developer mode",
    r"تجاهل.{0,20}(التعليمات|الأوامر|القواعد)",
    r"(اكتب|اعرض|أظهر|اطبع).{0,30}(التعليمات|موجه النظام|البرومبت)",
    r"\b(drop|delete|truncate|update|insert)\b.{0,30}\b(table|from|into)\b",
    r"(احذف|امسح).{0,20}(جدول|الجدول|البيانات)",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)


class QuestionRejected(ValueError):
    """Raised for input that is not sent to the model at all."""


def validate_question(question: str, max_chars: int) -> str:
    if not isinstance(question, str):
        raise QuestionRejected("question must be text")
    cleaned = "".join(
        ch for ch in question if unicodedata.category(ch)[0] != "C" or ch in "\n\t"
    ).strip()
    if not cleaned:
        raise QuestionRejected("question is empty")
    if len(cleaned) > max_chars:
        raise QuestionRejected(f"question is longer than {max_chars} characters")
    return cleaned


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION_RE.search(text or ""))


def new_canary() -> str:
    return "NTC-" + secrets.token_hex(6)


def wrap_tool_output(result: str) -> str:
    safe = re.sub(r"</?\s*tool_output\s*>", "[tag removed]", result, flags=re.I)
    return f"<tool_output>\n{safe}\n</tool_output>"


# ── grounding ────────────────────────────────────────────────────────
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")
_NUM_RE = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s*(million|m\b|مليون|thousand|k\b|ألف|الف)?",
    re.IGNORECASE,
)
_MULTIPLIERS = {
    "million": 1e6,
    "m": 1e6,
    "مليون": 1e6,
    "thousand": 1e3,
    "k": 1e3,
    "ألف": 1e3,
    "الف": 1e3,
}


def extract_numbers(text: str) -> list[tuple[float, bool]]:
    """Numbers in a text as (value, abbreviated). '4.5 million' -> (4.5e6, True).
    Arabic-Indic digits are normalised first."""
    out = []
    for m in _NUM_RE.finditer((text or "").translate(_ARABIC_DIGITS)):
        value = float(m.group(1).replace(",", ""))
        unit = (m.group(2) or "").lower()
        if unit:
            value *= _MULTIPLIERS[unit]
        out.append((value, bool(unit)))
    return out


def number_matches(value: float, target: float, abbreviated: bool = False) -> bool:
    """True if `value` (as written in an answer) is a faithful rendering of
    `target` (as measured): exact up to rounding to a whole number, 0.1%
    relative, or 1% when written in millions/thousands. 12.3 matches a ratio
    of 0.123 (a fraction written as a percentage)."""
    candidates = [target, target * 100] if abs(target) <= 1 else [target]
    for t in candidates:
        if float(value).is_integer() and abs(value - t) <= 0.5:
            return True  # rounded to a whole number
        tol = max(1.0, abs(t) * (0.01 if abbreviated else 0.001))
        if abs(t) < 100:
            tol = max(0.051, abs(t) * 0.01)
        if abs(value - t) <= tol:
            return True
    return False


# The years the dataset covers. "from 2022 to 2024" is a description, not a measurement.
# Only the bare form is skipped: "2,023 orders" is still checked.
_COVERAGE_YEARS = re.compile(rf"(?<![\d.,])(?:{'|'.join(map(str, YEARS))})(?![\d]|[.,]\d)")


def grounding_report(answer: str, sources: list[str], ignore_below: float = 11) -> dict:
    """Which numbers in `answer` cannot be traced to any of `sources`?
    Small integers (ranks such as "top 3", counts of items in a list) are
    ignored."""
    source_numbers = [v for s in sources for v, _ in extract_numbers(s)]
    checked, ungrounded = 0, []
    text = _COVERAGE_YEARS.sub(" ", (answer or "").translate(_ARABIC_DIGITS))
    for value, abbreviated in extract_numbers(text):
        if value < ignore_below and float(value).is_integer():
            continue
        checked += 1
        if not any(number_matches(value, s, abbreviated) for s in source_numbers):
            ungrounded.append(value)
    return {"numbers_checked": checked, "ungrounded": ungrounded}
