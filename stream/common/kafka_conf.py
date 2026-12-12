"""Build Kafka client configuration from environment variables.

One entry point, :func:`kafka_client_conf`, serves both clients we use:

* ``"confluent"``: a dict for ``confluent_kafka.Producer`` / ``Consumer`` (librdkafka names).
* ``"spark"``: a dict of ``kafka.*`` options for Spark Structured Streaming
  (``spark.readStream.format("kafka").options(**conf)``).

``KAFKA_AUTH`` picks the mode:

* ``plaintext``: local docker-compose broker, no TLS, no credentials (the default).
* ``sasl``: Aiven. SASL_SSL with SCRAM (``KAFKA_SASL_MECHANISM``, default ``SCRAM-SHA-256``),
  ``KAFKA_USER`` / ``KAFKA_PASSWORD`` and the project CA.
* ``cert``: mutual TLS with a client certificate and key.

The CA comes from ``KAFKA_CA_PEM_PATH`` (a file) or, for confluent-kafka only, ``KAFKA_CA_PEM``
(the PEM text itself, for the Hugging Face Space where secrets are strings, not files). Spark's
Kafka client reads the truststore from a file, so the Spark flavour needs ``KAFKA_CA_PEM_PATH``.

Error messages name the missing or invalid variables, never their values.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Literal

Flavor = Literal["confluent", "spark"]

AUTH_MODES = ("plaintext", "sasl", "cert")
SASL_MECHANISMS = ("SCRAM-SHA-256", "SCRAM-SHA-512")
DEFAULT_SASL_MECHANISM = "SCRAM-SHA-256"

_SCRAM_LOGIN_MODULE = "org.apache.kafka.common.security.scram.ScramLoginModule"


class KafkaConfError(ValueError):
    """Raised when the environment does not describe a usable Kafka connection."""


def _get(env: Mapping[str, str], name: str) -> str:
    return env.get(name, "").strip()


def _require(env: Mapping[str, str], *names: str) -> dict[str, str]:
    values = {name: _get(env, name) for name in names}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise KafkaConfError(f"missing environment variables: {', '.join(missing)}")
    return values


def _jaas_quote(value: str) -> str:
    """Quote a value for a JAAS config string (backslash and double quote escaped)."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def kafka_auth_mode(env: Mapping[str, str] | None = None) -> str:
    """Return the validated ``KAFKA_AUTH`` mode (``plaintext`` when unset)."""
    env = os.environ if env is None else env
    mode = (_get(env, "KAFKA_AUTH") or "plaintext").lower()
    if mode not in AUTH_MODES:
        raise KafkaConfError(f"KAFKA_AUTH must be one of {', '.join(AUTH_MODES)}")
    return mode


def _sasl_mechanism(env: Mapping[str, str]) -> str:
    mechanism = (_get(env, "KAFKA_SASL_MECHANISM") or DEFAULT_SASL_MECHANISM).upper()
    if mechanism not in SASL_MECHANISMS:
        raise KafkaConfError(f"KAFKA_SASL_MECHANISM must be one of {', '.join(SASL_MECHANISMS)}")
    return mechanism


def _confluent_ca(env: Mapping[str, str]) -> dict[str, str]:
    path = _get(env, "KAFKA_CA_PEM_PATH")
    if path:
        return {"ssl.ca.location": path}
    pem = _get(env, "KAFKA_CA_PEM")
    if pem:
        return {"ssl.ca.pem": pem}
    raise KafkaConfError("missing environment variables: KAFKA_CA_PEM_PATH or KAFKA_CA_PEM")


def _spark_ca(env: Mapping[str, str]) -> dict[str, str]:
    path = _get(env, "KAFKA_CA_PEM_PATH")
    if not path:
        hint = " (KAFKA_CA_PEM is set, but Spark needs a file)" if _get(env, "KAFKA_CA_PEM") else ""
        raise KafkaConfError(f"missing environment variables: KAFKA_CA_PEM_PATH{hint}")
    return {"kafka.ssl.truststore.type": "PEM", "kafka.ssl.truststore.location": path}


def _confluent_conf(env: Mapping[str, str], mode: str, bootstrap: str) -> dict[str, str]:
    conf = {"bootstrap.servers": bootstrap}
    if mode == "plaintext":
        conf["security.protocol"] = "PLAINTEXT"
    elif mode == "sasl":
        creds = _require(env, "KAFKA_USER", "KAFKA_PASSWORD")
        conf |= {
            "security.protocol": "SASL_SSL",
            "sasl.mechanism": _sasl_mechanism(env),
            "sasl.username": creds["KAFKA_USER"],
            "sasl.password": creds["KAFKA_PASSWORD"],
        }
        conf |= _confluent_ca(env)
    else:  # cert
        paths = _require(env, "KAFKA_CLIENT_CERT_PATH", "KAFKA_CLIENT_KEY_PATH")
        conf |= {
            "security.protocol": "SSL",
            "ssl.certificate.location": paths["KAFKA_CLIENT_CERT_PATH"],
            "ssl.key.location": paths["KAFKA_CLIENT_KEY_PATH"],
        }
        conf |= _confluent_ca(env)
    return conf


def _spark_conf(env: Mapping[str, str], mode: str, bootstrap: str) -> dict[str, str]:
    conf = {"kafka.bootstrap.servers": bootstrap}
    if mode == "plaintext":
        conf["kafka.security.protocol"] = "PLAINTEXT"
    elif mode == "sasl":
        creds = _require(env, "KAFKA_USER", "KAFKA_PASSWORD")
        jaas = (
            f"{_SCRAM_LOGIN_MODULE} required "
            f"username={_jaas_quote(creds['KAFKA_USER'])} "
            f"password={_jaas_quote(creds['KAFKA_PASSWORD'])};"
        )
        conf |= {
            "kafka.security.protocol": "SASL_SSL",
            "kafka.sasl.mechanism": _sasl_mechanism(env),
            "kafka.sasl.jaas.config": jaas,
        }
        conf |= _spark_ca(env)
    else:  # cert
        paths = _require(env, "KAFKA_CLIENT_CERT_PATH", "KAFKA_CLIENT_KEY_PATH")
        # A PEM keystore in the Java client is one file holding the private key and the
        # certificate chain, so Spark needs both variables to point at that combined file.
        if paths["KAFKA_CLIENT_CERT_PATH"] != paths["KAFKA_CLIENT_KEY_PATH"]:
            raise KafkaConfError(
                "Spark needs one PEM file with the client certificate and private key: "
                "set KAFKA_CLIENT_CERT_PATH and KAFKA_CLIENT_KEY_PATH to the same combined file"
            )
        conf |= {
            "kafka.security.protocol": "SSL",
            "kafka.ssl.keystore.type": "PEM",
            "kafka.ssl.keystore.location": paths["KAFKA_CLIENT_CERT_PATH"],
        }
        conf |= _spark_ca(env)
    return conf


def kafka_client_conf(flavor: Flavor, env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return Kafka client config for ``flavor`` built from ``env`` (default ``os.environ``).

    The result holds credentials in sasl mode: pass it to the client, never log it.
    """
    env = os.environ if env is None else env
    mode = kafka_auth_mode(env)
    bootstrap = _require(env, "KAFKA_BOOTSTRAP")["KAFKA_BOOTSTRAP"]
    if flavor == "confluent":
        return _confluent_conf(env, mode, bootstrap)
    if flavor == "spark":
        return _spark_conf(env, mode, bootstrap)
    raise KafkaConfError(f"unknown flavor {flavor!r}: use 'confluent' or 'spark'")
