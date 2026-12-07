# scripts/

Scripts that touch **live** services (Kaggle downloads, Aiven, the Google Cloud VM, Hugging Face uploads)
live here, and only you run them. Each reads its credentials from `.env`.

Planned (see BUILD.md):
- `record_replay.py`: records an hour of live alerts, health and notes into `docs/replay/` for the
  GitHub Pages fallback (Phase 09).
