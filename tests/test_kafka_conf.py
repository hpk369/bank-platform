"""Tests for stream.common.kafka_conf: every auth mode, both flavours, and the error paths."""

from __future__ import annotations

import pytest

from stream.common.kafka_conf import (
    Flavor,
    KafkaConfError,
    kafka_auth_mode,
    kafka_client_conf,
)

BOOT = "broker.example:12345"
SECRET = 's3cr3t-pa"ss\\word'


def sasl_env(**extra: str) -> dict[str, str]:
    env = {
        "KAFKA_BOOTSTRAP": BOOT,
        "KAFKA_AUTH": "sasl",
        "KAFKA_USER": "avnadmin",
        "KAFKA_PASSWORD": SECRET,
        "KAFKA_CA_PEM_PATH": "/secrets/ca.pem",
    }
    env.update(extra)
    return env


def cert_env(**extra: str) -> dict[str, str]:
    env = {
        "KAFKA_BOOTSTRAP": BOOT,
        "KAFKA_AUTH": "cert",
        "KAFKA_CA_PEM_PATH": "/secrets/ca.pem",
        "KAFKA_CLIENT_CERT_PATH": "/secrets/client.pem",
        "KAFKA_CLIENT_KEY_PATH": "/secrets/client.pem",
    }
    env.update(extra)
    return env


# --- mode selection -------------------------------------------------------------------------


def test_auth_defaults_to_plaintext() -> None:
    assert kafka_auth_mode({}) == "plaintext"
    assert kafka_auth_mode({"KAFKA_AUTH": "  "}) == "plaintext"


def test_auth_is_case_insensitive() -> None:
    assert kafka_auth_mode({"KAFKA_AUTH": "SASL"}) == "sasl"


def test_unknown_auth_mode_rejected() -> None:
    with pytest.raises(KafkaConfError, match="KAFKA_AUTH"):
        kafka_client_conf("confluent", {"KAFKA_BOOTSTRAP": BOOT, "KAFKA_AUTH": "oauth"})


def test_reads_os_environ_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("KAFKA_AUTH", "KAFKA_SASL_MECHANISM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KAFKA_BOOTSTRAP", "localhost:9092")
    assert kafka_client_conf("confluent")["bootstrap.servers"] == "localhost:9092"


def test_unknown_flavor_rejected() -> None:
    with pytest.raises(KafkaConfError, match="flavor"):
        kafka_client_conf("java", {"KAFKA_BOOTSTRAP": BOOT})  # type: ignore[arg-type]


@pytest.mark.parametrize("flavor", ["confluent", "spark"])
def test_bootstrap_required(flavor: Flavor) -> None:
    with pytest.raises(KafkaConfError, match="KAFKA_BOOTSTRAP"):
        kafka_client_conf(flavor, {"KAFKA_AUTH": "plaintext"})


# --- plaintext ------------------------------------------------------------------------------


def test_plaintext_confluent() -> None:
    assert kafka_client_conf("confluent", {"KAFKA_BOOTSTRAP": BOOT}) == {
        "bootstrap.servers": BOOT,
        "security.protocol": "PLAINTEXT",
    }


def test_plaintext_spark() -> None:
    assert kafka_client_conf("spark", {"KAFKA_BOOTSTRAP": BOOT}) == {
        "kafka.bootstrap.servers": BOOT,
        "kafka.security.protocol": "PLAINTEXT",
    }


def test_plaintext_ignores_credentials() -> None:
    env = sasl_env(KAFKA_AUTH="plaintext")
    flavors: tuple[Flavor, ...] = ("confluent", "spark")
    for flavor in flavors:
        conf = kafka_client_conf(flavor, env)
        assert SECRET not in "".join(conf.values())


# --- sasl -----------------------------------------------------------------------------------


def test_sasl_confluent() -> None:
    assert kafka_client_conf("confluent", sasl_env()) == {
        "bootstrap.servers": BOOT,
        "security.protocol": "SASL_SSL",
        "sasl.mechanism": "SCRAM-SHA-256",
        "sasl.username": "avnadmin",
        "sasl.password": SECRET,
        "ssl.ca.location": "/secrets/ca.pem",
    }


def test_sasl_spark() -> None:
    conf = kafka_client_conf("spark", sasl_env())
    assert conf == {
        "kafka.bootstrap.servers": BOOT,
        "kafka.security.protocol": "SASL_SSL",
        "kafka.sasl.mechanism": "SCRAM-SHA-256",
        "kafka.sasl.jaas.config": (
            "org.apache.kafka.common.security.scram.ScramLoginModule required "
            'username="avnadmin" password="s3cr3t-pa\\"ss\\\\word";'
        ),
        "kafka.ssl.truststore.type": "PEM",
        "kafka.ssl.truststore.location": "/secrets/ca.pem",
    }


@pytest.mark.parametrize("flavor", ["confluent", "spark"])
def test_sasl_mechanism_512(flavor: Flavor) -> None:
    conf = kafka_client_conf(flavor, sasl_env(KAFKA_SASL_MECHANISM="scram-sha-512"))
    key = "sasl.mechanism" if flavor == "confluent" else "kafka.sasl.mechanism"
    assert conf[key] == "SCRAM-SHA-512"


def test_sasl_mechanism_rejects_plain() -> None:
    with pytest.raises(KafkaConfError, match="KAFKA_SASL_MECHANISM"):
        kafka_client_conf("confluent", sasl_env(KAFKA_SASL_MECHANISM="PLAIN"))


@pytest.mark.parametrize("flavor", ["confluent", "spark"])
@pytest.mark.parametrize("missing", ["KAFKA_USER", "KAFKA_PASSWORD"])
def test_sasl_requires_credentials(flavor: Flavor, missing: str) -> None:
    env = sasl_env()
    del env[missing]
    with pytest.raises(KafkaConfError, match=missing):
        kafka_client_conf(flavor, env)


def test_sasl_confluent_accepts_inline_ca() -> None:
    env = sasl_env(KAFKA_CA_PEM="-----BEGIN CERTIFICATE-----\nabc\n-----END CERTIFICATE-----")
    del env["KAFKA_CA_PEM_PATH"]
    conf = kafka_client_conf("confluent", env)
    assert conf["ssl.ca.pem"].startswith("-----BEGIN CERTIFICATE-----")
    assert "ssl.ca.location" not in conf


def test_ca_path_wins_over_inline_ca() -> None:
    conf = kafka_client_conf("confluent", sasl_env(KAFKA_CA_PEM="pem-text"))
    assert conf["ssl.ca.location"] == "/secrets/ca.pem"
    assert "ssl.ca.pem" not in conf


def test_sasl_confluent_requires_some_ca() -> None:
    env = sasl_env()
    del env["KAFKA_CA_PEM_PATH"]
    with pytest.raises(KafkaConfError, match="KAFKA_CA_PEM_PATH or KAFKA_CA_PEM"):
        kafka_client_conf("confluent", env)


def test_sasl_spark_needs_ca_file_not_inline() -> None:
    env = sasl_env(KAFKA_CA_PEM="pem-text")
    del env["KAFKA_CA_PEM_PATH"]
    with pytest.raises(KafkaConfError, match="Spark needs a file"):
        kafka_client_conf("spark", env)


# --- cert -----------------------------------------------------------------------------------


def test_cert_confluent() -> None:
    env = cert_env(KAFKA_CLIENT_KEY_PATH="/secrets/client.key")
    assert kafka_client_conf("confluent", env) == {
        "bootstrap.servers": BOOT,
        "security.protocol": "SSL",
        "ssl.certificate.location": "/secrets/client.pem",
        "ssl.key.location": "/secrets/client.key",
        "ssl.ca.location": "/secrets/ca.pem",
    }


def test_cert_spark() -> None:
    assert kafka_client_conf("spark", cert_env()) == {
        "kafka.bootstrap.servers": BOOT,
        "kafka.security.protocol": "SSL",
        "kafka.ssl.keystore.type": "PEM",
        "kafka.ssl.keystore.location": "/secrets/client.pem",
        "kafka.ssl.truststore.type": "PEM",
        "kafka.ssl.truststore.location": "/secrets/ca.pem",
    }


def test_cert_spark_needs_combined_pem() -> None:
    with pytest.raises(KafkaConfError, match="same combined file"):
        kafka_client_conf("spark", cert_env(KAFKA_CLIENT_KEY_PATH="/secrets/client.key"))


@pytest.mark.parametrize("flavor", ["confluent", "spark"])
def test_cert_requires_paths(flavor: Flavor) -> None:
    env = cert_env()
    del env["KAFKA_CLIENT_CERT_PATH"]
    with pytest.raises(KafkaConfError, match="KAFKA_CLIENT_CERT_PATH"):
        kafka_client_conf(flavor, env)


# --- no secret leaks in errors --------------------------------------------------------------


def test_errors_never_contain_secret_values() -> None:
    broken_envs = [
        sasl_env(KAFKA_SASL_MECHANISM="PLAIN"),
        {k: v for k, v in sasl_env().items() if k != "KAFKA_CA_PEM_PATH"},
        {k: v for k, v in sasl_env().items() if k != "KAFKA_USER"},
    ]
    flavors: tuple[Flavor, ...] = ("confluent", "spark")
    for env in broken_envs:
        for flavor in flavors:
            with pytest.raises(KafkaConfError) as info:
                kafka_client_conf(flavor, env)
            assert SECRET not in str(info.value)
