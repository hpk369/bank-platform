"""notes.faithfulness: template, citations, numbers, identifiers, rules and banned phrases."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from notes.faithfulness import check_note, split_sections

EVIDENCE: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "evidence_fraud.json").read_text()
)

GOOD = """Summary
Transaction ulb-201457 was flagged with model score 0.934 against a threshold of 0.412 [E1]. The amount 2125.87 is above the training cut [E3].

Red flags
- Model score 0.934 is at or above the threshold 0.412 [E2]
- Amount 2125.87 is above the 99.9th percentile of training amounts (1017.97) [E3]
- V14 = -9.32, lower than 99.9% of legitimate transactions in training [E4]

What's unknown
- V1-V28 are anonymised PCA components with no published meaning [E9]; the cardholder's history is not in the evidence.

Recommended next step
- Review the case and contact the cardholder through the usual channel before any action.
"""


def codes(note: str) -> list[str]:
    return [i["code"] for i in check_note(note, EVIDENCE)["issues"]]


def claims(note: str, code: str) -> list[str]:
    return [i["claim"] for i in check_note(note, EVIDENCE)["issues"] if i["code"] == code]


# --- the happy path -------------------------------------------------------------------------


def test_good_note_is_grounded() -> None:
    result = check_note(GOOD, EVIDENCE)
    assert result == {"grounded": True, "issues": []}


@pytest.mark.parametrize(
    "style",
    [
        lambda h: f"## {h}",
        lambda h: f"**{h}**",
        lambda h: f"**{h}:**",
        lambda h: f"{h}:",
        lambda h: f"### {h.upper()}",
    ],
)
def test_heading_styles(style: Any) -> None:
    note = GOOD
    for h in ("Summary", "Red flags", "What's unknown", "Recommended next step"):
        note = note.replace(f"{h}\n", f"{style(h)}\n", 1)
    assert check_note(note, EVIDENCE)["grounded"], check_note(note, EVIDENCE)["issues"]


def test_curly_apostrophe_heading() -> None:
    assert check_note(GOOD.replace("What's unknown", "What’s unknown"), EVIDENCE)["grounded"]


def test_numbers_with_thousands_separator_and_trailing_zero() -> None:
    note = GOOD.replace("The amount 2125.87", "The amount 2,125.87").replace(
        "model score 0.934 against", "model score 0.9340 against"
    )
    assert check_note(note, EVIDENCE)["grounded"]


def test_citation_lists_and_bare_evidence_ids() -> None:
    note = GOOD.replace("[E3].\n\nRed", "[E3, E7]. See E5.\n\nRed")
    assert check_note(note, EVIDENCE)["grounded"]


def test_word_fraud_in_dataset_name_is_allowed() -> None:
    note = GOOD.replace("the cardholder's history", "the ULB credit-card fraud dataset history")
    assert check_note(note, EVIDENCE)["grounded"]


# --- template -------------------------------------------------------------------------------


def test_missing_section() -> None:
    note = GOOD.replace("What's unknown\n", "")
    assert "missing_section" in codes(note)


def test_section_order() -> None:
    a, b = GOOD.split("Red flags\n")
    red, rest = b.split("What's unknown\n")
    note = "Red flags\n" + red + a + "What's unknown\n" + rest
    assert "section_order" in codes(note)


def test_empty_section() -> None:
    note = GOOD.replace(
        "- Review the case and contact the cardholder through the usual channel before any action.\n",
        "",
    )
    assert claims(note, "empty_section") == ["Recommended next step"]


def test_summary_word_limit() -> None:
    long = " ".join(["flagged"] * 41)
    note = GOOD.replace("Summary\n", f"Summary\n{long}\n", 1)
    assert "summary_too_long" in codes(note)
    spans, _ = split_sections(GOOD)
    a, b = spans["Summary"]
    existing = len(
        [w for w in GOOD[a:b].replace("[E1]", "").replace("[E3]", "").split() if w != "."]
    )
    exactly = " ".join(["flagged"] * (40 - existing))
    at_limit = GOOD.replace("Summary\n", f"Summary\n{exactly}\n", 1)
    assert "summary_too_long" not in codes(at_limit)
    assert "summary_too_long" in codes(at_limit.replace("Summary\n", "Summary\nflagged ", 1))


def test_split_sections_spans() -> None:
    spans, order = split_sections(GOOD)
    assert order == ["Summary", "Red flags", "What's unknown", "Recommended next step"]
    a, b = spans["Red flags"]
    assert GOOD[a:b].strip().startswith("- Model score 0.934")


# --- citations ------------------------------------------------------------------------------


def test_uncited_red_flag() -> None:
    note = GOOD.replace(
        "legitimate transactions in training [E4]", "legitimate transactions in training"
    )
    assert claims(note, "uncited_red_flag") == [
        "- V14 = -9.32, lower than 99.9% of legitimate transactions in training"
    ]


def test_red_flags_must_be_bullets() -> None:
    note = (
        GOOD.replace("- Model score 0.934 is", "Model score 0.934 is")
        .replace("- Amount", "Amount")
        .replace("- V14", "V14")
    )
    assert "uncited_red_flag" in codes(note)


@pytest.mark.parametrize("cite", ["[E12]", "[E1, E99]", "[E0]"])
def test_unknown_evidence_id(cite: str) -> None:
    note = GOOD.replace("[E4]", cite)
    assert "unknown_evidence_id" in codes(note)


# --- numbers --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "old,new,claim",
    [
        ("score 0.934 against", "score 0.93 against", "0.93"),  # rounded
        ("The amount 2125.87", "The amount 2125.9", "2125.9"),
        ("(1017.97)", "(1018)", "1018"),
        ("99.9% of legitimate", "99% of legitimate", "99"),
        ("V14 = -9.32", "V14 = 9.32", "9.32"),  # sign dropped
        ("before any action.", "within 3 days.", "3"),  # invented number
        ("threshold of 0.412", "threshold of 0.5", "0.5"),
    ],
)
def test_numbers_must_come_from_evidence(old: str, new: str, claim: str) -> None:
    assert old in GOOD
    assert claims(GOOD.replace(old, new, 1), "number_not_in_evidence") == [claim]


def test_hyphen_range_is_not_a_sign() -> None:
    note = GOOD.replace("before any action.", "within 3-5 days.")
    assert claims(note, "number_not_in_evidence") == ["3", "5"]


def test_issue_offsets_point_at_the_claim() -> None:
    note = GOOD.replace("score 0.934 against", "score 0.93 against", 1)
    for issue in check_note(note, EVIDENCE)["issues"]:
        assert note[issue["start"] : issue["end"]] == issue["claim"]


# --- identifiers, hashes, rules -------------------------------------------------------------


@pytest.mark.parametrize("ident", ["V15", "ulb-999999", "E10x"])
def test_identifier_not_in_evidence(ident: str) -> None:
    note = GOOD.replace("the cardholder's history", f"{ident} history")
    assert claims(note, "identifier_not_in_evidence") == [ident]


def test_untruncated_hash() -> None:
    note = GOOD.replace("the cardholder's history", "wallet 3fa9c2d81b7e44a09f1c history")
    assert claims(note, "untruncated_hash") == ["3fa9c2d81b7e44a09f1c"]


def test_rule_that_did_not_fire() -> None:
    note = GOOD.replace("the cardholder's history", "REPEAT_AMOUNT history")
    assert claims(note, "unknown_rule") == ["REPEAT_AMOUNT"]
    assert check_note(GOOD.replace("the cardholder's history", "HIGH_AMOUNT history"), EVIDENCE)[
        "grounded"
    ]


# --- banned phrases -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phrase",
    [
        "This is fraudulent.",
        "This transaction is fraud.",
        "It was a clear case of fraud.",
        "The cardholder committed it.",
        "Probably a stolen card.",
        "Possible money laundering.",
        "A criminal pattern.",
        "The fraudster acted fast.",
        "This is confirmed.",
        "The owner is guilty.",
    ],
)
def test_banned_phrases(phrase: str) -> None:
    note = GOOD.replace("the cardholder's history is not in the evidence.", phrase)
    assert any(c.startswith("banned_phrase") for c in codes(note)), phrase


# --- edge cases -----------------------------------------------------------------------------


def test_empty_note() -> None:
    assert codes("   ") == ["empty_note"]


def test_too_long() -> None:
    note = GOOD + ("\nflagged" * 400)
    assert "too_long" in codes(note)


def test_result_is_json_serialisable_and_deterministic() -> None:
    note = GOOD.replace("0.934 against", "0.93 against").replace("[E4]", "[E77]")
    a, b = check_note(note, EVIDENCE), check_note(note, EVIDENCE)
    assert a == b and json.loads(json.dumps(a)) == a
    assert a["grounded"] is False


# --- compatibility with the fraud lane's real evidence format ------------------------------


def test_note_quoting_fraud_lane_evidence_is_grounded(trained_fraud: Any) -> None:
    import pandas as pd

    from stream.fraud_scoring import load_bundle, repeat_counts, score_alerts

    df = pd.read_parquet(trained_fraud.out / "ulb_replay.parquet")
    df["produced_at"] = pd.Timestamp("2026-12-12T10:00:00Z")
    df["repeat_count"] = repeat_counts(df["amount"], df["source_time_s"], 60)
    alerts = score_alerts(load_bundle(trained_fraud.model), df)
    assert alerts
    for alert in alerts[:25]:
        items = alert["evidence"]["items"]
        flags = [i for i in items if i["kind"] in ("rule", "driver")]
        context = next(i for i in items if i["kind"] == "context")
        note = "\n".join(
            [
                "Summary",
                f"{items[0]['text']} [{items[0]['id']}].",
                "",
                "Red flags",
                *[f"- {i['text']} [{i['id']}]" for i in flags],
                "",
                "What's unknown",
                f"- {context['text']} [{context['id']}]",
                "",
                "Recommended next step",
                "- Review the case before any action.",
            ]
        )
        result = check_note(note, alert["evidence"])
        assert result["grounded"], (note, result["issues"])
