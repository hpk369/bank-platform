# scripts/

Scripts that touch **live** services (Kaggle downloads, Aiven, the Google Cloud VM, Hugging Face uploads)
live here, and only you run them. Each reads its credentials from `.env`.

Now:
- `publish_data.py`: uploads `data/out/`, `labels/`, `data/manifest.json` and `data/DATA_CARD.md`
  to the private HF dataset repo (`HF_DATASET_REPO`). Runs the data checks first; refuses a
  public repo. `--dry-run` lists the files.

Planned (see BUILD.md):
- `record_replay.py`: records an hour of live alerts, health and notes into `docs/replay/` for the
  GitHub Pages fallback (Phase 09).
