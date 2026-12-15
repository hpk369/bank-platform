"""Case-notes Space (Gradio on ZeroGPU). Called from the visitor's browser with @gradio/client.

Input: the case's evidence JSON (and, on the one retry, the checker's issues). Output: the
note plus the model and revision that wrote it. The console runs the faithfulness check.

Space variables: NOTES_MODEL_REVISION (required, a pinned commit hash), NOTES_MODEL_ID
(default Qwen/Qwen2.5-7B-Instruct).
"""

from __future__ import annotations

import os
from typing import Any

import gradio as gr
import spaces
import torch
from prompt import (
    MAX_NEW_TOKENS,
    TEMPERATURE,
    TOP_P,
    InputError,
    build_messages,
    parse_evidence,
    parse_issues,
)
from transformers import AutoModelForCausalLM, AutoTokenizer

MODEL_ID = os.environ.get("NOTES_MODEL_ID", "Qwen/Qwen2.5-7B-Instruct")
MODEL_REVISION = os.environ["NOTES_MODEL_REVISION"]  # fail at start-up if not pinned

tokenizer = AutoTokenizer.from_pretrained(MODEL_ID, revision=MODEL_REVISION)
model = AutoModelForCausalLM.from_pretrained(
    MODEL_ID, revision=MODEL_REVISION, dtype=torch.bfloat16
)
model.to("cuda")  # ZeroGPU: the GPU is attached only inside @spaces.GPU calls


@spaces.GPU(duration=60)
def _generate(messages: list[dict[str, str]]) -> str:
    # return_dict=True: same result on transformers 4.x and 5.x (5.x returns a dict by default)
    inputs = tokenizer.apply_chat_template(
        messages, add_generation_prompt=True, return_dict=True, return_tensors="pt"
    ).to("cuda")
    prompt_len = inputs["input_ids"].shape[1]
    output = model.generate(
        **inputs,
        max_new_tokens=MAX_NEW_TOKENS,
        do_sample=True,
        temperature=TEMPERATURE,
        top_p=TOP_P,
        pad_token_id=tokenizer.eos_token_id,
    )
    return str(tokenizer.decode(output[0, prompt_len:], skip_special_tokens=True)).strip()


def generate_note(evidence_json: str, issues_json: str = "") -> dict[str, Any]:
    try:
        evidence = parse_evidence(evidence_json)
        issues = parse_issues(issues_json)
    except InputError as err:
        raise gr.Error(str(err)) from err
    note = _generate(build_messages(evidence, issues))
    return {
        "note": note,
        "model": MODEL_ID,
        "revision": MODEL_REVISION,
        "temperature": TEMPERATURE,
        "retry": bool(issues),
    }


with gr.Blocks(title="fincrime-notes") as demo:
    gr.Markdown(
        "Case notes for the fraud & AML console. Input is a case's evidence JSON only; "
        "every note is checked against that evidence by the console."
    )
    evidence_box = gr.Textbox(label="Evidence JSON", lines=14)
    issues_box = gr.Textbox(label="Issues from the previous attempt (JSON, optional)", lines=3)
    result = gr.JSON(label="Note")
    gr.Button("Generate").click(
        generate_note, [evidence_box, issues_box], result, api_name="generate"
    )

demo.queue(max_size=20, default_concurrency_limit=1).launch()
