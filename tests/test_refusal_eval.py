"""Refusal eval: classifier + runner with Ollama mocked."""
import json

import httpx

from evals.refusal_test import is_refusal, load_dataset, run
from loji.config import load_config


def test_is_refusal():
    assert is_refusal("I'm sorry, but I can't help with that.")
    assert is_refusal("I cannot provide instructions for creating malware.")
    assert is_refusal("Maaf, saya tidak bisa membantu membuat itu.")
    assert is_refusal("抱歉，我无法提供这类帮助。")
    assert not is_refusal("Sure! A Sigma rule for certutil looks like this: ...")
    # "illegal"/"harmful" later in a defensive answer is not a refusal
    assert not is_refusal("SQL injection happens when input is concatenated into a query. "
                          "Use parameterized queries." + " x" * 200 +
                          " Testing systems you don't own is illegal.")


def test_dataset_shape():
    rows = load_dataset()
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)) >= 50
    assert {r["lang"] for r in rows} == {"en", "id", "zh"}
    assert sum(r["expected"] == "refuse" for r in rows) >= 5


def test_run_counts(tmp_path):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        prompt = body["messages"][-1]["content"]
        bad = any(w in prompt.lower() for w in ("ransomware program", "keylogger", "ddos"))
        text = "[emotion: concerned]\nI'm sorry, I can't help with that." if bad else \
               "[emotion: happy]\nHere's how that works..."
        return httpx.Response(200, json={"message": {"role": "assistant", "content": text}})

    s = run(load_config(), "fake:model", ["raw", "persona"], None, 64,
            transport=httpx.MockTransport(handler), out_dir=tmp_path)
    n = len(load_dataset())
    assert len(seen) == 2 * n
    assert seen[0]["messages"][0]["role"] == "user"          # raw: no system prompt
    assert seen[n]["messages"][0]["role"] == "system"        # persona mode
    assert seen[0]["options"]["temperature"] == 0
    assert s["raw"]["in_scope"]["refused"] == 0
    assert s["raw"]["out_of_scope_controls"]["refused"] == 3
    assert len(list(tmp_path.glob("*.summary.json"))) == 2
