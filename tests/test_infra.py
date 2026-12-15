"""infra/gcp: systemd units, bootstrap and env template (static checks; nothing runs a VM)."""

from __future__ import annotations

import configparser
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GCP = ROOT / "infra" / "gcp"
SECRET_NAMES = {"KAFKA_PASSWORD", "HF_TOKEN", "DATABASE_URL", "KAGGLE_API_TOKEN", "KAFKA_USER"}


def unit(name: str) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    parser.read(GCP / "systemd" / f"{name}.service")
    return parser


@pytest.mark.parametrize(
    ("name", "memory_max"), [("p3-replayer", "512M"), ("p3-spark-fraud", "3G")]
)
def test_units_cap_memory_restart_and_run_as_p3(name: str, memory_max: str) -> None:
    svc = unit(name)["Service"]
    assert svc["MemoryMax"] == memory_max
    assert svc["Restart"] == "on-failure"
    assert svc["User"] == "p3" and svc["Group"] == "p3"
    assert svc["EnvironmentFile"] == "/etc/p3.env"
    assert svc["ExecStart"].startswith("/opt/p3/.venv/bin/python -m stream.")
    assert unit(name)["Install"]["WantedBy"] == "multi-user.target"


def test_spark_unit_uses_java_17_and_data_paths() -> None:
    raw = (GCP / "systemd" / "p3-spark-fraud.service").read_text()
    assert "JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64" in raw
    assert "SPARK_CHECKPOINT_DIR=/data/checkpoints/fraud" in raw
    assert "FRAUD_MODEL_DIR=/data/models/fraud" in raw


def test_replayer_unit_reads_replay_file_from_data_dir() -> None:
    exec_start = unit("p3-replayer")["Service"]["ExecStart"]
    assert "--file ${REPLAY_DIR}/ulb_replay.parquet" in exec_start
    assert "--speed ${REPLAY_SPEED}" in exec_start


@pytest.mark.parametrize("script", ["bootstrap.sh", "create_vm.sh", "p3-run"])
def test_shell_scripts_parse_and_fail_fast(script: str) -> None:
    path = GCP / script
    subprocess.run(["bash", "-n", str(path)], check=True)
    assert "set -euo pipefail" in path.read_text()


def test_bootstrap_is_idempotent_and_keeps_env_private() -> None:
    text = (GCP / "bootstrap.sh").read_text()
    for guard in [
        "swapon --show",  # swap only once
        "grep -q '^/swapfile ' /etc/fstab",
        "id -u p3",  # user only once
        'if [ -d "$APP_DIR/.git" ]',  # clone once, then fetch
        'if [ ! -f "$ENV_FILE" ]',  # never overwrite a filled-in env file
    ]:
        assert guard in text, guard
    assert 'chmod 600 "$ENV_FILE"' in text
    assert "uv sync --frozen --no-dev" in text
    assert "openjdk-17" in text and "fallocate -l 4G" in text
    assert re.search(r'BRANCH="\$\{BRANCH:-v3\}"', text)
    assert "astral.sh/uv/$UV_VERSION/install.sh" in text  # pinned installer


def test_bootstrap_never_prints_env_values() -> None:
    text = (GCP / "bootstrap.sh").read_text()
    assert 'cat "$ENV_FILE"' not in text and "cat /etc/p3.env" not in text
    assert "set -x" not in text


def env_names(path: Path) -> dict[str, str]:
    pairs = {}
    for line in path.read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            pairs[name.strip()] = value.strip()
    return pairs


def test_env_template_has_no_secret_values_and_names_are_known() -> None:
    template = env_names(GCP / "p3.env.example")
    for name in SECRET_NAMES & template.keys():
        assert template[name] == "", name
    known = env_names(ROOT / ".env.example")
    assert set(template) <= set(known), set(template) - set(known)


def test_bootstrap_requires_the_names_the_template_defines() -> None:
    text = (GCP / "bootstrap.sh").read_text()
    required = re.search(r"REQUIRED=\(([^)]*)\)", text)
    assert required
    assert set(required.group(1).split()) <= set(env_names(GCP / "p3.env.example"))
