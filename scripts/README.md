# scripts/

Scripts that touch **live** services (Kaggle downloads, Aiven, the Google Cloud VM, Hugging Face uploads)
live here, and only you run them. Each reads its credentials from `.env`.

Now:
- `publish_data.py`: uploads `data/out/`, `labels/`, `data/manifest.json` and `data/DATA_CARD.md`
  to the private HF dataset repo (`HF_DATASET_REPO`). Runs the data checks first; refuses a
  public repo. `--dry-run` lists the files.
- `publish_model.py`: uploads `models/artifacts/fraud_model.txt` and `fraud_meta.json` to the
  private HF model repo (`HF_MODEL_REPO`) under `fraud/`. Refuses a public repo. `--dry-run`.
- `fetch_artifacts.py`: runs on the VM. Downloads the model and `out/ulb_replay.parquet` (never
  labels) into `FRAUD_MODEL_DIR` and `REPLAY_DIR`.
- `build_space.py` + `deploy_space.sh` (`make deploy-console`): stage the console Space's files
  and upload them to `CONSOLE_SPACE_ID`.

Planned (see BUILD.md):
- `record_replay.py`: records an hour of live alerts, health and notes into `docs/replay/` for the
  GitHub Pages fallback (Phase 09).
