# Worker VM (`p3-workers`)

The VM runs the replayer and the Spark fraud job as two **systemd services**: Linux's built-in
way to keep a program running in the background, start it at boot, and restart it if it crashes.
Everything below runs either on your Mac or on the VM; each step says which.

| File | What it is |
| --- | --- |
| `create_vm.sh` | The `gcloud` command that creates the VM (for rebuilds; `p3-workers` exists) |
| `bootstrap.sh` | Sets up or updates the VM. Safe to run again any time |
| `p3.env.example` | Template for `/etc/p3.env`, the VM's settings and secrets (names only here) |
| `p3-run` | `sudo p3-run <command>`: runs a command as the `p3` user with `/etc/p3.env` loaded |
| `systemd/p3-replayer.service` | Replayer service, capped at 512 MB, restarts on failure |
| `systemd/p3-spark-fraud.service` | Spark fraud service, capped at 3 GB, restarts on failure |

Layout on the VM: code in `/opt/p3` (branch `v3`), model in `/data/models/fraud`, replay file in
`/data/out`, Spark checkpoint in `/data/checkpoints/fraud`, settings in `/etc/p3.env` (only root
can read it), Kafka CA in `/etc/p3/ca.pem`. **No labels are ever copied to the VM.**

## First-time setup

**1. Mac: publish the model** (after `make train-fraud`). Needs `HF_MODEL_REPO` and a write
`HF_TOKEN` in `.env`:

    uv run --env-file .env python scripts/publish_model.py --dry-run
    uv run --env-file .env python scripts/publish_model.py

**2. Mac: copy the bootstrap script and the Aiven CA certificate to the VM** (your home folder there):

    gcloud compute scp infra/gcp/bootstrap.sh ~/secrets/p3/ca.pem p3-workers:~ --zone northamerica-northeast2-a

(If your CA file has another name, use that path. It's the "CA certificate" on the Aiven Kafka
service's Overview page.)

**3. Mac: open a shell on the VM:**

    gcloud compute ssh p3-workers --zone northamerica-northeast2-a

**4. VM: run the bootstrap.** The first run installs everything, then stops and lists the settings
it still needs:

    sudo bash bootstrap.sh

**5. VM: put the CA certificate in place** (owner root, readable by the `p3` user only), then
delete the copy in your home folder:

    sudo install -o root -g p3 -m 640 ~/ca.pem /etc/p3/ca.pem && rm ~/ca.pem

**6. VM: fill in the settings.** `nano` is a simple editor: arrow keys to move, type to edit,
`Ctrl-O` then `Enter` to save, `Ctrl-X` to exit.

    sudo nano /etc/p3.env

Fill `KAFKA_BOOTSTRAP` (Aiven Service URI, `host:port`), `KAFKA_PASSWORD` (user `avnadmin`), `KAFKA_USER`,
`HF_TOKEN` (a **read** token is enough), `HF_DATASET_REPO`, `HF_MODEL_REPO`. Leave the rest.

**7. VM: run the bootstrap again.** This time it downloads the model and replay file and starts both services:

    sudo bash /opt/p3/infra/gcp/bootstrap.sh

## Checking it works (Block 3 gate, part 1)

    systemctl status p3-replayer p3-spark-fraud           # both "active (running)"
    journalctl -u p3-spark-fraud -f                        # live log; Ctrl-C to stop watching
    sudo p3-run python -m stream.tail_alerts --count 10 --timeout 600

`tail_alerts` reads new alerts from Aiven and ends with `PASS` when each has 3 drivers, evidence
IDs and no label fields. At `REPLAY_SPEED=20` alerts are sparse (fraud is ~0.17% of
transactions), so give it a few minutes. The first Spark start also downloads the Kafka connector
(about a minute).

## Day to day

| Task | Command (on the VM) |
| --- | --- |
| Deploy the latest `v3` | `sudo bash /opt/p3/infra/gcp/bootstrap.sh` |
| Restart / stop | `sudo systemctl restart p3-spark-fraud` · `sudo systemctl stop p3-replayer p3-spark-fraud` |
| Logs since 1 h | `journalctl -u p3-replayer --since "1 hour ago"` |
| Change the replay pace | edit `REPLAY_SPEED` in `/etc/p3.env`, then `sudo systemctl restart p3-replayer` |
| New model | Mac: `make train-fraud` + `publish_model.py`; VM: `sudo p3-run python scripts/fetch_artifacts.py && sudo systemctl restart p3-spark-fraud` |
| Memory / swap | `free -h` · `systemctl status p3-spark-fraud` shows "Memory: … (max: 3.0G)" |

If Spark is killed for memory, `journalctl -u p3-spark-fraud` shows `oom-kill`. Check
`SPARK_DRIVER_MEMORY` (1g) before raising the 3 GB cap; the resize option is `e2-highmem-2`.
