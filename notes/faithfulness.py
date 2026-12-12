"""Deterministic faithfulness check for an LLM case note against its evidence JSON.

``check_note(note, evidence)`` returns ``{"grounded": bool, "issues": [...]}``. A note is
grounded only when it has no issues. Each issue has a ``code``, the offending ``claim`` text,
its ``start``/``end`` offsets in the note (for highlighting) and a short ``detail``.

Rules (BUILD-PLAN section 3, rules 4 and 5):
* Template: sections Summary / Red flags / What's unknown / Recommended next step, in that
  order, none empty; Summary at most 40 words.
* Every red-flag bullet cites at least one evidence ID ``[E#]``; every cited ID exists.
* Every number, amount and percentage in the note appears in the evidence (equal as a
  decimal, so 0.930 matches 0.93 but 0.93 does not match 0.934; signs must match).
* Every identifier containing a digit (V14, ulb-012345, a hash prefix) appears in the
  evidence; full-length hashes (16+ hex characters) are not allowed at all.
* Rule names (ALL_CAPS_WITH_UNDERSCORES) must be ones in the evidence.
* No accusatory or banned phrases ("fraudulent", "criminal", "laundered", ...).

If grounding fails, fix the prompt; never loosen this checker.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

SECTIONS = ["Summary", "Red flags", "What's unknown", "Recommended next step"]
SUMMARY_MAX_WORDS = 40
MAX_NOTE_CHARS = 2500

BANNED: list[tuple[str, str]] = [
    (r"\bfraudulent(ly)?\b", "accusation"),
    (r"\bfraudsters?\b", "accusation"),
    (
        r"\b(is|was|are|were|be|been)\s+(a\s+|an\s+)?(clear\s+|definite\s+|confirmed\s+)?(case\s+of\s+)?fraud\b",
        "accusation",
    ),
    (r"\bcommit(s|ted|ting)?\b", "accusation"),
    (r"\bcriminals?\b", "accusation"),
    (r"\bcrimes?\b", "accusation"),
    (r"\bguilty\b", "accusation"),
    (r"\blaunder(s|ed|ing|er|ers)?\b", "accusation"),
    (r"\bstolen\b", "accusation"),
    (r"\bthie(f|ves)\b", "accusation"),
    (r"\bscam(s|mer|mers)?\b", "accusation"),
    (r"\bperpetrators?\b", "accusation"),
    (r"\b(confirmed|proven|definitely)\b", "overclaim"),
]

CITATION = re.compile(r"\[\s*(E\d+(?:\s*,\s*E\d+)*)\s*\]")
HEX_HASH = re.compile(r"\b[0-9a-fA-F]{16,}\b")
# A token of letters/digits/underscores (hyphen-joined parts allowed) with at least one letter
# and one digit: V14, ulb-012345, E3, a hash prefix like 3fa9c2.
IDENT = re.compile(r"(?<![\w.-])(?=[\w-]*[A-Za-z])(?=[\w-]*\d)\w+(?:-\w+)*(?![\w-])")
RULE_NAME = re.compile(r"\b[A-Z]{2,}(?:_[A-Z]{2,})+\b")
# A sign counts only at the start of a token ("= -9.32", not the hyphen in "3-5").
NUMBER = re.compile(r"(?<![\w.])[-−+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")


@dataclass(frozen=True)
class Issue:
    code: str
    claim: str
    start: int
    end: int
    detail: str


# --- evidence side --------------------------------------------------------------------------


def _evidence_strings(evidence: dict[str, Any]) -> list[str]:
    out = [str(evidence.get("case_id", "")), str(evidence.get("dataset", ""))]
    for item in evidence.get("items", []):
        out.append(str(item.get("text", "")))
        for value in (item.get("data") or {}).values():
            out.append(value if isinstance(value, str) else json.dumps(value))
    return out


def _decimal(token: str) -> Decimal | None:
    cleaned = token.replace(",", "").replace("−", "-").lstrip("+")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _numbers(text: str) -> list[tuple[Decimal, str, int, int]]:
    found = []
    for m in NUMBER.finditer(text):
        value = _decimal(m.group(0))
        if value is not None:
            found.append((value, m.group(0), m.start(), m.end()))
    return found


@dataclass(frozen=True)
class EvidenceIndex:
    ids: frozenset[str]
    numbers: frozenset[Decimal]
    identifiers: frozenset[str]
    rule_names: frozenset[str]


def index_evidence(evidence: dict[str, Any]) -> EvidenceIndex:
    strings = _evidence_strings(evidence)
    numbers: set[Decimal] = set()
    identifiers: set[str] = set()
    rules: set[str] = set()
    for s in strings:
        masked = IDENT.sub(lambda m: " " * len(m.group(0)), s)
        numbers |= {v for v, *_ in _numbers(masked)}
        for m in IDENT.finditer(s):
            token = m.group(0).lower()
            identifiers.add(token)
            identifiers |= {p for p in token.split("-") if IDENT.fullmatch(p)}
        rules |= set(RULE_NAME.findall(s))
    ids = frozenset(str(i.get("id")) for i in evidence.get("items", []))
    identifiers |= {i.lower() for i in ids}
    return EvidenceIndex(ids, frozenset(numbers), frozenset(identifiers), frozenset(rules))


# --- note side ------------------------------------------------------------------------------


def _normalise_heading(line: str) -> str:
    text = line.strip().strip("#*_ ").rstrip(":").strip("*_ ").replace("’", "'")
    return text.lower()


def split_sections(note: str) -> tuple[dict[str, tuple[int, int]], list[str]]:
    """Map section name -> (content start, content end) and the order headings appeared in."""
    wanted = {s.lower(): s for s in SECTIONS}
    heads: list[tuple[str, int, int]] = []
    pos = 0
    for line in note.splitlines(keepends=True):
        name = wanted.get(_normalise_heading(line))
        if name:
            heads.append((name, pos, pos + len(line)))
        pos += len(line)
    spans: dict[str, tuple[int, int]] = {}
    for k, (name, _, body_start) in enumerate(heads):
        body_end = heads[k + 1][1] if k + 1 < len(heads) else len(note)
        spans.setdefault(name, (body_start, body_end))
    return spans, [h[0] for h in heads]


def _mask(note: str, spans: list[tuple[int, int]]) -> str:
    chars = list(note)
    for a, b in spans:
        for i in range(a, b):
            if chars[i] != "\n":
                chars[i] = " "
    return "".join(chars)


def check_note(note: str, evidence: dict[str, Any]) -> dict[str, Any]:
    issues: list[Issue] = []

    def add(code: str, claim: str, start: int, end: int, detail: str) -> None:
        issues.append(Issue(code, claim, start, end, detail))

    if not note.strip():
        add("empty_note", "", 0, 0, "the note is empty")
        return _result(issues)
    if len(note) > MAX_NOTE_CHARS:
        add("too_long", "", 0, len(note), f"more than {MAX_NOTE_CHARS} characters")

    idx = index_evidence(evidence)
    spans, order = split_sections(note)

    # Template
    for name in SECTIONS:
        if name not in spans:
            add("missing_section", name, 0, 0, f"section '{name}' is missing")
    present = [s for s in order if s in SECTIONS]
    if [s for s in SECTIONS if s in present] != list(dict.fromkeys(present)):
        add("section_order", "", 0, 0, "sections are not in the template order")
    for name, (a, b) in spans.items():
        if not CITATION.sub("", note[a:b]).strip():
            add("empty_section", name, a, b, f"section '{name}' is empty")
    if "Summary" in spans:
        a, b = spans["Summary"]
        words = [w for w in CITATION.sub("", note[a:b]).split() if re.search(r"\w", w)]
        if len(words) > SUMMARY_MAX_WORDS:
            add(
                "summary_too_long",
                note[a:b].strip(),
                a,
                b,
                f"{len(words)} words (max {SUMMARY_MAX_WORDS})",
            )

    # Citations
    cite_spans: list[tuple[int, int]] = []
    for m in CITATION.finditer(note):
        cite_spans.append((m.start(), m.end()))
        for eid in re.split(r"\s*,\s*", m.group(1)):
            if eid not in idx.ids:
                add(
                    "unknown_evidence_id",
                    m.group(0),
                    m.start(),
                    m.end(),
                    f"{eid} is not in the evidence",
                )
    if "Red flags" in spans:
        a, b = spans["Red flags"]
        pos = a
        bullets = 0
        for line in note[a:b].splitlines(keepends=True):
            if BULLET.match(line):
                bullets += 1
                if not CITATION.search(line):
                    add(
                        "uncited_red_flag",
                        line.strip(),
                        pos,
                        pos + len(line.rstrip("\n")),
                        "red flag without an [E#] citation",
                    )
            pos += len(line)
        if bullets == 0 and note[a:b].strip():
            add(
                "uncited_red_flag",
                note[a:b].strip(),
                a,
                b,
                "red flags must be bullets, each citing [E#]",
            )

    # Headings and citations are not claims.
    head_spans = []
    pos = 0
    for line in note.splitlines(keepends=True):
        if _normalise_heading(line) in {s.lower() for s in SECTIONS}:
            head_spans.append((pos, pos + len(line)))
        pos += len(line)
    claims = _mask(note, cite_spans + head_spans)

    for m in HEX_HASH.finditer(claims):
        add("untruncated_hash", m.group(0), m.start(), m.end(), "show hashes truncated")
    hash_spans = [(m.start(), m.end()) for m in HEX_HASH.finditer(claims)]
    claims = _mask(claims, hash_spans)

    ident_spans = []
    for m in IDENT.finditer(claims):
        ident_spans.append((m.start(), m.end()))
        if m.group(0).lower() not in idx.identifiers:
            add("identifier_not_in_evidence", m.group(0), m.start(), m.end(), "not in the evidence")
    numbers_text = _mask(claims, ident_spans)

    for value, text, start, end in _numbers(numbers_text):
        if value not in idx.numbers:
            add(
                "number_not_in_evidence",
                text,
                start,
                end,
                "not in the evidence (copy numbers exactly)",
            )

    for m in RULE_NAME.finditer(claims):
        if m.group(0) not in idx.rule_names:
            add("unknown_rule", m.group(0), m.start(), m.end(), "rule did not fire for this case")

    for pattern, code in BANNED:
        for m in re.finditer(pattern, claims, flags=re.IGNORECASE):
            add(
                f"banned_phrase:{code}",
                m.group(0),
                m.start(),
                m.end(),
                "say 'flagged' or 'labelled in the dataset'",
            )

    return _result(issues)


def _result(issues: list[Issue]) -> dict[str, Any]:
    ordered = sorted(issues, key=lambda i: (i.start, i.code))
    return {"grounded": not ordered, "issues": [asdict(i) for i in ordered]}
