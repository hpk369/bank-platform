#!/usr/bin/env bash
# Set up (or update) the worker VM. Safe to run again: every step checks before it changes.
# Run on the VM as root:   sudo bash bootstrap.sh
#
# What it does, in order:
#   1. installs Java 17, git, curl              6. creates /data/{checkpoints,models,out}
#   2. adds a 4 GB swap file                    7. creates /etc/p3.env (mode 600) from the template
#   3. creates the `p3` service user            8. installs the systemd units and `p3-run`
#   4. installs uv (pinned version)             9. if /etc/p3.env is filled in: downloads the model
#   5. clones/updates branch v3 in /opt/p3         and replay file, then (re)starts the services
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/hpk369/bank-platform.git}"
BRANCH="${BRANCH:-v3}"
UV_VERSION="0.11.32"
APP_DIR=/opt/p3
APP_HOME=/var/lib/p3
ENV_FILE=/etc/p3.env
SERVICES=(p3-replayer p3-spark-fraud)
REQUIRED=(KAFKA_BOOTSTRAP KAFKA_USER KAFKA_PASSWORD KAFKA_CA_PEM_PATH HF_TOKEN HF_DATASET_REPO HF_MODEL_REPO)

say() { printf '\n== %s\n' "$*"; }
as_p3() { runuser -u p3 -- env HOME="$APP_HOME" PATH="/usr/local/bin:/usr/bin:/bin" "$@"; }

if [ "$(id -u)" != 0 ]; then
  echo "Run with sudo: sudo bash $0" >&2
  exit 1
fi

say "1. packages (Java 17 for Spark 3.5)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq openjdk-17-jre-headless git curl ca-certificates >/dev/null

say "2. 4 GB swap"
if ! swapon --show=NAME --noheadings | grep -qx /swapfile; then
  if [ ! -f /swapfile ]; then
    fallocate -l 4G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile >/dev/null
  fi
  swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab

say "3. service user p3"
id -u p3 >/dev/null 2>&1 || useradd --system --create-home --home-dir "$APP_HOME" --shell /usr/sbin/nologin p3

say "4. uv $UV_VERSION"
if [ "$(uv --version 2>/dev/null | cut -d' ' -f2)" != "$UV_VERSION" ]; then
  curl -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" \
    | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
fi

say "5. code: $BRANCH in $APP_DIR"
install -d -o p3 -g p3 -m 755 "$APP_DIR"
if [ -d "$APP_DIR/.git" ]; then
  # The VM only runs code: local edits there are thrown away on purpose.
  as_p3 git -C "$APP_DIR" fetch --quiet origin "$BRANCH"
  as_p3 git -C "$APP_DIR" reset --quiet --hard FETCH_HEAD
else
  as_p3 git clone --quiet --branch "$BRANCH" --single-branch "$REPO_URL" "$APP_DIR"
fi
as_p3 bash -c "cd '$APP_DIR' && uv sync --frozen --no-dev --quiet"
echo "at commit $(as_p3 git -C "$APP_DIR" rev-parse --short HEAD)"

say "6. data directories"
install -d -o p3 -g p3 -m 750 /data /data/checkpoints /data/models /data/models/fraud /data/out

say "7. /etc/p3.env and /etc/p3/"
if [ ! -f "$ENV_FILE" ]; then
  install -m 600 -o root -g root "$APP_DIR/infra/gcp/p3.env.example" "$ENV_FILE"
  echo "created $ENV_FILE from the template"
fi
chown root:root "$ENV_FILE"
chmod 600 "$ENV_FILE"
install -d -o root -g p3 -m 750 /etc/p3   # holds ca.pem; readable by the p3 user

say "8. systemd units and p3-run"
install -m 644 "$APP_DIR"/infra/gcp/systemd/p3-*.service /etc/systemd/system/
install -m 755 "$APP_DIR/infra/gcp/p3-run" /usr/local/bin/p3-run
systemctl daemon-reload
systemctl enable --quiet "${SERVICES[@]}"

say "9. artifacts and services"
# Names only: values are never printed.
missing=$(set -a; . "$ENV_FILE"; set +a
  for n in "${REQUIRED[@]}"; do [ -n "${!n:-}" ] || printf '%s ' "$n"; done)
ca_path=$(set -a; . "$ENV_FILE"; set +a; printf '%s' "${KAFKA_CA_PEM_PATH:-}")
if [ -n "$missing" ]; then
  echo "Not starting yet. Fill in these values in $ENV_FILE (sudo nano $ENV_FILE): $missing"
  echo "Then run this script again."
  exit 0
fi
if [ ! -r "$ca_path" ]; then
  echo "Not starting yet: the Kafka CA file $ca_path is missing (see infra/gcp/README.md)."
  exit 0
fi
chown root:p3 "$ca_path"
chmod 640 "$ca_path"
p3-run python scripts/fetch_artifacts.py
systemctl restart "${SERVICES[@]}"
sleep 5
systemctl --no-pager --lines=0 status "${SERVICES[@]}" || true
echo
echo "Done. Follow the logs with: journalctl -u p3-replayer -u p3-spark-fraud -f"
