---
title: fincrime-notes
emoji: 📝
colorFrom: gray
colorTo: gray
sdk: gradio
sdk_version: 6.33.0
app_file: app.py
pinned: false
license: mit
short_description: Evidence-grounded case notes for the fraud & AML console
---

# fincrime-notes

Writes analyst case notes from a case's evidence JSON with an open model
(`Qwen/Qwen2.5-7B-Instruct`, pinned by `NOTES_MODEL_REVISION`) on ZeroGPU, temperature 0.2,
at most 350 new tokens. Template: Summary (at most 40 words) / Red flags with `[E#]` citations /
What's unknown / Recommended next step.

The console calls this Space from the visitor's browser and checks every note against the
evidence (numbers, IDs and citations must match; accusatory wording is rejected). The data is
real public data (ULB credit-card fraud, Elliptic); no real customer is affected.

Source: `notes_space/` in hpk369/bank-platform (branch v3).
