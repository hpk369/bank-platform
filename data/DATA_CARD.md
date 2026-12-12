# Data card

Real data, replayed timing, no real customers affected. Only the two public datasets below are
used. Raw and prepared files are never committed: `data/raw/`, `data/out/` and `labels/` are
gitignored, and prepared files go to the private Hugging Face dataset repo (`HF_DATASET_REPO`).
`data/manifest.json` records the sha256 of every downloaded file.

## Datasets

| Lane | Dataset | Source | Licence |
| --- | --- | --- | --- |
| Fraud | Credit Card Fraud Detection (ULB Machine Learning Group, Worldline) | Kaggle `mlg-ulb/creditcardfraud` | TODO: confirm on the Kaggle page, and whether re-hosting on the HF Hub is allowed |
| AML | Elliptic Data Set | Kaggle `ellipticco/elliptic-data-set` | TODO: confirm on the Kaggle page, and whether re-hosting on the HF Hub is allowed |

Until the licences are confirmed, the HF dataset repo stays private (`scripts/publish_data.py`
refuses to upload to a public repo).

## Citations

- ULB: Andrea Dal Pozzolo, Olivier Caelen, Reid A. Johnson and Gianluca Bontempi. *Calibrating
  Probability with Undersampling for Unbalanced Classification.* IEEE Symposium on Computational
  Intelligence and Data Mining (CIDM), 2015.
- Elliptic: Mark Weber, Giacomo Domeniconi, Jie Chen, Daniel Karl I. Weidele, Claudio Bellei,
  Tom Robinson and Charles E. Leiserson. *Anti-Money Laundering in Bitcoin: Experimenting with
  Graph Convolutional Networks for Financial Forensics.* KDD Workshop on Anomaly Detection in
  Finance, 2019.

## What's real

- **ULB:** real European card transactions over two days in September 2013. `Time` (seconds from
  the first transaction) and `Amount` are original; `V1`–`V28` are PCA components released to
  protect cardholders, so they have no published meaning. We describe them only relatively
  (for example "lower than 99.9% of legitimate transactions in training").
- **Elliptic:** real Bitcoin transactions from the public ledger, grouped into 49 time steps,
  with directed payment-flow edges. Each transaction is labelled illicit, licit or unknown by
  the dataset authors. Feature columns are anonymised (93 local, 72 aggregated over neighbours).

## What we derive

| File | Contents | Labels? |
| --- | --- | --- |
| `data/out/ulb_{train,valid,replay}.parquet` | `event_id`, `source_time_s`, `amount`, `v1`–`v28` | no |
| `labels/ulb_labels.parquet` | `event_id`, `split`, `label` (1 = labelled fraud) | yes, evaluator and training only |
| `data/out/elliptic_features.parquet` | `event_id`, `time_step`, `local_*`, `agg_*`, label-free graph features | no |
| `data/out/elliptic_replay.parquet` | `event_id`, `time_step` for steps 35–49 | no |
| `data/out/elliptic_edges.parquet` | `src`, `dst`, `time_step` (step the edge is revealed) | no |
| `labels/elliptic_labels.parquet` | `event_id`, `time_step`, `split`, `label` | yes, evaluator and training only |

Splits are fixed: ULB sorted by `Time`, first 70% train, next 10% validation, last 20% replay;
Elliptic steps 1–34 train, 35–49 replay. Only replay rows are streamed.

Graph features (`in_degree`, `out_degree`, `reach_2hop`, `out_reach_2hop`, `in_reach_2hop`) use
only edges revealed up to a transaction's own step and no labels.

## Caveats

- Event timing on the console is replayed, not live; no real customer or wallet is affected.
- Labels are the dataset authors' labels, not findings of wrongdoing. The console says
  "flagged" or "labelled illicit in the dataset", never more, and shows hashes truncated.
- ULB is heavily imbalanced; accuracy is meaningless, so the scorecards report PR-AUC and recall
  at a fixed false-positive rate.
- About three quarters of Elliptic transactions are labelled unknown; they are excluded from
  training and from labelled metrics.
- Elliptic edges only join transactions within the same time step, so no feature here uses
  neighbours' labels (that would need same-step test labels).
- Detection on Elliptic is known to drop in later time steps; the AML scorecard reports
  per-step recall rather than hiding it.
