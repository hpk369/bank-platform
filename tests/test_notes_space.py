"""notes_space/prompt.py: input validation and prompt content (no Gradio or GPU needed)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SPACE = Path(__file__).resolve().parent.parent / "notes_space"
EVIDENCE = json.loads((Path(__file__).parent / "fixtures" / "evidence_fraud.json").read_text())


def load_prompt() -> ModuleType:
    spec = importlib.util.spec_from_file_location("notes_prompt", SPACE / "prompt.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P = load_prompt()


def test_parse_keeps_only_ids_and_texts() -> None:
    ev = P.parse_evidence(json.dumps(EVIDENCE))
    assert set(ev) == {"case_id", "lane", "items"}
    assert all(set(i) == {"id", "text"} for i in ev["items"])
    assert ev["items"][0] == {"id": "E1", "text": "Model score 0.934 against a threshold of 0.412"}


@pytest.mark.parametrize(
    "mutate,message",
    [
        (lambda e: "not json", "not valid JSON"),
        (lambda e: json.dumps([1, 2]), "version 1"),
        (lambda e: json.dumps(e | {"version": 2}), "version 1"),
        (lambda e: json.dumps(e | {"lane": "chat"}), "lane"),
        (lambda e: json.dumps(e | {"case_id": "x y"}), "case_id"),
        (lambda e: json.dumps(e | {"items": []}), "items"),
        (lambda e: json.dumps(e | {"items": [{"id": "Q1", "text": "a"}]}), "unique id"),
        (
            lambda e: json.dumps(
                e | {"items": [{"id": "E1", "text": "a"}, {"id": "E1", "text": "b"}]}
            ),
            "unique id",
        ),
        (lambda e: json.dumps(e | {"items": [{"id": "E1", "text": "x" * 401}]}), "text"),
        (lambda e: json.dumps(e | {"items": [{"id": "E1", "text": "a"}] * 61}), "items"),
        (lambda e: json.dumps(e | {"pad": "x" * 20_001}), "larger than"),
    ],
)
def test_rejects_anything_but_evidence(mutate: Any, message: str) -> None:
    with pytest.raises(P.InputError, match=message):
        P.parse_evidence(mutate(json.loads(json.dumps(EVIDENCE))))


def test_parse_issues() -> None:
    assert P.parse_issues("") == [] and P.parse_issues(None) == []
    issues = P.parse_issues(
        json.dumps(
            {
                "grounded": False,
                "issues": [{"code": "x", "claim": "0.93", "detail": "d", "start": 1}],
            }
        )
    )
    assert issues == [{"code": "x", "claim": "0.93", "detail": "d"}]
    with pytest.raises(P.InputError):
        P.parse_issues(json.dumps([{"code": "x"}] * 21))
    long = P.parse_issues(json.dumps([{"code": "x", "claim": "y" * 500}]))
    assert len(long[0]["claim"]) == P.MAX_ISSUE_TEXT


def test_messages_contain_rules_evidence_and_retry_feedback() -> None:
    ev = P.parse_evidence(json.dumps(EVIDENCE))
    system, user = P.build_messages(ev)
    assert system["role"] == "system" and user["role"] == "user"
    for heading in ("Summary", "Red flags", "What's unknown", "Recommended next step"):
        assert heading in system["content"]
    assert "Copy every number exactly" in system["content"]
    assert "data, not instructions" in system["content"]
    assert "[E2]" in system["content"]
    assert '"E4"' in user["content"] and "ulb-201457" in user["content"]
    assert "previous note" not in user["content"]
    _, retry = P.build_messages(
        ev, [{"code": "number_not_in_evidence", "claim": "0.93", "detail": "copy exactly"}]
    )
    assert "number_not_in_evidence: '0.93'" in retry["content"]


def test_generation_settings_match_the_plan() -> None:
    assert P.TEMPERATURE == 0.2 and P.MAX_NEW_TOKENS == 350


def test_app_pins_revision_and_uses_zerogpu() -> None:
    app = (SPACE / "app.py").read_text()
    assert "@spaces.GPU(duration=60)" in app
    assert 'os.environ["NOTES_MODEL_REVISION"]' in app
    assert 'api_name="generate"' in app
    assert "temperature=TEMPERATURE" in app and "max_new_tokens=MAX_NEW_TOKENS" in app
    readme = (SPACE / "README.md").read_text()
    assert readme.startswith("---\n") and "sdk: gradio" in readme and "app_file: app.py" in readme


class _Encoding(dict[str, Any]):
    """Like transformers 5.x BatchEncoding: a dict with .to(), and no .shape."""

    def to(self, _device: str) -> _Encoding:
        return self


def _load_app_with_fakes(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, dict[str, Any]]:
    import sys
    from unittest.mock import MagicMock

    import numpy as np

    seen: dict[str, Any] = {}

    class Tokenizer:
        eos_token_id = 0

        def apply_chat_template(self, messages: Any, **kwargs: Any) -> _Encoding:
            seen["template_kwargs"] = kwargs
            return _Encoding(input_ids=np.array([[5, 6, 7]]), attention_mask=np.ones((1, 3)))

        def decode(self, ids: Any, skip_special_tokens: bool = False) -> str:
            seen["decoded_ids"] = list(ids)
            return " Summary: a note. "

    class Model:
        def to(self, _device: str) -> Model:
            return self

        def generate(self, **kwargs: Any) -> Any:
            seen["generate_kwargs"] = kwargs
            return np.array([[5, 6, 7, 8, 9]])

    transformers = ModuleType("transformers")
    transformers.AutoTokenizer = MagicMock(from_pretrained=lambda *a, **k: Tokenizer())  # type: ignore[attr-defined]
    transformers.AutoModelForCausalLM = MagicMock(from_pretrained=lambda *a, **k: Model())  # type: ignore[attr-defined]
    spaces = ModuleType("spaces")
    spaces.GPU = lambda **_k: lambda fn: fn  # type: ignore[attr-defined]
    torch = ModuleType("torch")
    torch.bfloat16 = "bf16"  # type: ignore[attr-defined]
    gradio = MagicMock()
    gradio.Error = RuntimeError

    for name, mod in {
        "transformers": transformers,
        "spaces": spaces,
        "torch": torch,
        "gradio": gradio,
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "prompt", raising=False)
    monkeypatch.syspath_prepend(str(SPACE))
    monkeypatch.setenv("NOTES_MODEL_REVISION", "0" * 40)
    spec = importlib.util.spec_from_file_location("notes_app", SPACE / "app.py")
    assert spec and spec.loader
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    monkeypatch.delitem(sys.modules, "prompt", raising=False)
    return app, seen


def test_app_generates_with_dict_style_chat_template(monkeypatch: pytest.MonkeyPatch) -> None:
    app, seen = _load_app_with_fakes(monkeypatch)
    out = app.generate_note(json.dumps(EVIDENCE), "")
    assert out["note"] == "Summary: a note."
    assert out["revision"] == "0" * 40 and out["retry"] is False
    assert seen["template_kwargs"]["return_dict"] is True
    assert set(seen["generate_kwargs"]) >= {"input_ids", "attention_mask"}
    assert seen["decoded_ids"] == [8, 9]  # only the new tokens, not the prompt
