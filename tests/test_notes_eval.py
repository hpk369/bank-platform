"""eval.make_notes_golden and eval.run_notes_eval with synthetic data and a fake Space."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from eval import make_notes_golden as mg
from eval import run_notes_eval as rn
from tests.conftest import TrainedFraud

EVIDENCE = json.loads((Path(__file__).parent / "fixtures" / "evidence_fraud.json").read_text())


def quoting_note(evidence: dict[str, Any], tamper: bool = False) -> str:
    items = evidence["items"]
    flags = [i for i in items if i["kind"] in ("rule", "driver")]
    summary = items[0]["text"].replace("0.934", "0.93") if tamper else items[0]["text"]
    return "\n".join(
        [
            "Summary",
            f"{summary} [{items[0]['id']}].",
            "",
            "Red flags",
            *[f"- {i['text']} [{i['id']}]" for i in flags],
            "",
            "What's unknown",
            "- The cardholder's history is not in the evidence.",
            "",
            "Recommended next step",
            "- Review the case before any action.",
        ]
    )


class FakeSpace:
    def __init__(self, bad_first: bool = False, always_bad: bool = False) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.bad_first = bad_first
        self.always_bad = always_bad

    def predict(self, *args: Any, api_name: str | None = None) -> Any:
        assert api_name == "/generate"
        self.calls.append(args)
        evidence = json.loads(args[0])
        tamper = self.always_bad or (self.bad_first and len(self.calls) == 1)
        return {"note": quoting_note(evidence, tamper), "model": "fake/model", "revision": "abc123"}


def case(evidence: dict[str, Any]) -> dict[str, Any]:
    return mg.golden_case(
        {
            "event_id": evidence["case_id"],
            "rules": ["MODEL_HIGH", "HIGH_AMOUNT"],
            "evidence": evidence,
        }
    )


def test_golden_case_fields() -> None:
    c = case(EVIDENCE)
    assert c["must_mention"] == ["0.934", "2125.87"]
    assert c["must_cite"] == ["E2", "E3"]
    assert "fraudulent" in c["must_not_say"]


def test_grounded_first_try() -> None:
    space = FakeSpace()
    r = rn.run_case(space, case(EVIDENCE))
    assert r.grounded and r.grounded_first_try and r.passed and r.attempts == 1
    assert space.calls[0][1] == ""  # no issues on the first call


def test_one_retry_with_issues() -> None:
    space = FakeSpace(bad_first=True)
    r = rn.run_case(space, case(EVIDENCE))
    assert r.grounded and not r.grounded_first_try and r.attempts == 2
    sent = json.loads(space.calls[1][1])
    assert sent[0]["code"] == "number_not_in_evidence" and sent[0]["claim"] == "0.93"


def test_never_more_than_one_retry() -> None:
    space = FakeSpace(always_bad=True)
    r = rn.run_case(space, case(EVIDENCE))
    assert not r.grounded and r.attempts == 2 and len(space.calls) == 2


def test_must_mention_and_banned() -> None:
    c = case(EVIDENCE) | {"must_mention": ["0.934", "1234.56"], "must_not_say": ["review"]}
    r = rn.run_case(FakeSpace(), c)
    assert r.missing_mentions == ["1234.56"] and r.banned_found == ["review"] and not r.passed


def test_render_scorecard() -> None:
    results = [
        rn.run_case(FakeSpace(), case(EVIDENCE)),
        rn.run_case(FakeSpace(always_bad=True), case(EVIDENCE)),
    ]
    text = rn.render(results, generated_at="2026-12-12T00:00:00Z")
    assert "Grounded: **1/2** (1/2 on the first try" in text
    assert "`fake/model@abc123`" in text
    assert "number_not_in_evidence: '0.93'" in text


def test_bad_space_response() -> None:
    class Broken:
        def predict(self, *args: Any, api_name: str | None = None) -> Any:
            return "oops"

    with pytest.raises(RuntimeError, match="unexpected Space response"):
        rn.run_case(Broken(), case(EVIDENCE))


def test_main_requires_space_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NOTES_SPACE_ID", raising=False)
    assert rn.main([]) == 1


def test_build_golden_from_replay(trained_fraud: TrainedFraud) -> None:
    cases = mg.build(trained_fraud.out, trained_fraud.model)
    assert len(cases) == 10
    assert len({c["case_id"] for c in cases}) == 10
    assert any("REPEAT_AMOUNT" in c["rules"] for c in cases)
    for c in cases:
        assert len([i for i in c["evidence"]["items"] if i["kind"] == "driver"]) == 3
        assert all(m in json.dumps(c["evidence"]) for m in c["must_mention"])
        assert "label" not in json.dumps(c).lower().replace("labelled", "")
    # every golden case can be answered by a note that only quotes its evidence
    for c in cases:
        assert rn.run_case(FakeSpace(), c).grounded


def test_pick_cases_prefers_rule_mix() -> None:
    def alert(i: int, rules: list[str], score: float) -> dict[str, Any]:
        return {"event_id": f"ulb-{i:06d}", "rules": rules, "score": score}

    alerts = [alert(i, ["MODEL_HIGH"], 0.9 - i / 100) for i in range(20)]
    alerts += [alert(100, ["REPEAT_AMOUNT"], 0.01), alert(101, ["HIGH_AMOUNT"], 0.02)]
    picked = mg.pick_cases(alerts, 5)
    ids = [a["event_id"] for a in picked]
    assert ids[:2] == ["ulb-000100", "ulb-000101"]
    assert len(ids) == 5
