"""data.checks: all PASS on a good prepare; FAIL on wrong counts or a leaked label column."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from data import checks
from data.checks import PUBLISHED, run_checks
from tests.conftest import FIXTURE_EXPECTED, Prepared


def test_all_checks_pass_on_fixtures(prepared: Prepared) -> None:
    results = run_checks(prepared.out, prepared.labels, FIXTURE_EXPECTED)
    assert results, "no checks ran"
    assert [r.line() for r in results if not r.ok] == []
    assert all(r.line().startswith("PASS") for r in results)


def test_published_expectations_match_build_plan() -> None:
    assert (PUBLISHED.ulb_rows, PUBLISHED.ulb_fraud) == (284_807, 492)
    assert (PUBLISHED.elliptic_txns, PUBLISHED.elliptic_edges, PUBLISHED.elliptic_steps) == (
        203_769,
        234_355,
        49,
    )
    assert (PUBLISHED.elliptic_illicit, PUBLISHED.elliptic_licit) == (4_545, 42_019)
    total = PUBLISHED.elliptic_illicit + PUBLISHED.elliptic_licit + PUBLISHED.elliptic_unknown
    assert total == PUBLISHED.elliptic_txns


def test_wrong_count_fails(prepared: Prepared) -> None:
    results = run_checks(prepared.out, prepared.labels, replace(FIXTURE_EXPECTED, ulb_fraud=3))
    failed = [r.name for r in results if not r.ok]
    assert failed == ["ULB labelled fraud"]


@pytest.mark.parametrize("file", ["ulb_replay", "elliptic_features", "elliptic_replay"])
def test_leaked_label_column_fails(prepared: Prepared, file: str) -> None:
    path = prepared.out / f"{file}.parquet"
    df = pd.read_parquet(path)
    df["Class"] = 0
    df.to_parquet(path, index=False)
    failed = [
        r.name for r in run_checks(prepared.out, prepared.labels, FIXTURE_EXPECTED) if not r.ok
    ]
    assert f"{file} has no label columns" in failed


def test_replay_outside_steps_fails(prepared: Prepared) -> None:
    path = prepared.out / "elliptic_replay.parquet"
    df = pd.read_parquet(path)
    df.loc[0, "time_step"] = 34
    df.to_parquet(path, index=False)
    failed = [
        r.name for r in run_checks(prepared.out, prepared.labels, FIXTURE_EXPECTED) if not r.ok
    ]
    assert "elliptic_replay only steps 35-49" in failed


def test_missing_files_fail(tmp_path: Path) -> None:
    results = run_checks(tmp_path / "out", tmp_path / "labels", FIXTURE_EXPECTED)
    assert len(results) == 2 and not any(r.ok for r in results)


def test_main_exit_code_and_output(
    prepared: Prepared, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(checks, "PUBLISHED", FIXTURE_EXPECTED)
    args = ["--out", str(prepared.out), "--labels", str(prepared.labels)]
    assert checks.main(args) == 0
    assert "0 failed" in capsys.readouterr().out
    monkeypatch.setattr(checks, "PUBLISHED", PUBLISHED)
    assert checks.main([*args, "--only", "ulb"]) == 1
    assert "FAIL  ULB rows: 20 (expected 284807)" in capsys.readouterr().out


def test_column_mismatch_is_reported_briefly(prepared: Prepared) -> None:
    path = prepared.out / "ulb_valid.parquet"
    pd.read_parquet(path).drop(columns=["v3"]).assign(extra=1).to_parquet(path, index=False)
    results = run_checks(prepared.out, prepared.labels, FIXTURE_EXPECTED)
    (bad,) = [r for r in results if r.name == "ulb_valid columns"]
    assert not bad.ok
    assert bad.detail == "missing ['v3'], unexpected ['extra']"
