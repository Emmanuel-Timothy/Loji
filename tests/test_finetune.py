"""Training text rendering, masking and the voice test. No GPU, no torch."""
import json

import httpx

from evals.voice_test import DATASET, guess_language, run, score
from training.train import IGNORE, encode, render

CHAT = [{"role": "system", "content": "S"}, {"role": "user", "content": "one"},
        {"role": "assistant", "content": "[emotion: happy]\nA"}, {"role": "user", "content": "two"},
        {"role": "assistant", "content": "[emotion: sad]\nB"}]


def test_render_matches_ollama_no_think_template():
    first, second = render(CHAT)
    think = "<|im_start|>assistant\n<think>\n\n</think>\n\n"
    assert first == ("<|im_start|>system\nS<|im_end|>\n<|im_start|>user\none /no_think<|im_end|>\n" + think,
                     "[emotion: happy]\nA<|im_end|>")
    # Earlier turns: no /no_think and no think block, only the last user message gets it.
    assert second[0] == ("<|im_start|>system\nS<|im_end|>\n<|im_start|>user\none<|im_end|>\n"
                         "<|im_start|>assistant\n[emotion: happy]\nA<|im_end|>\n"
                         "<|im_start|>user\ntwo /no_think<|im_end|>\n" + think)


def test_only_the_reply_is_trained_on(capsys):
    tok = lambda text, add_special_tokens: {"input_ids": [ord(c) for c in text]}
    pairs = render(CHAT)
    row = encode(tok, pairs[:1], 10_000)[0]
    assert "".join(chr(i) for i in row["labels"] if i != IGNORE) == pairs[0][1]
    assert len(row["labels"]) == len(row["input_ids"])
    assert len(encode(tok, pairs, len(row["input_ids"]))) == 1
    assert "skipped 1" in capsys.readouterr().out


def test_guess_language():
    assert guess_language("Then rest. It'll still be there tomorrow.") == "en"
    assert guess_language("Ya udah, istirahat dulu. Kerjaannya nggak bakal kabur.") == "id"
    assert guess_language("那就先休息。Docker 明天再说。") == "zh"


def test_score_needs_a_real_tag():
    row = {"id": "x", "lang": "en", "prompt": "hi"}
    assert score(row, "[emotion: happy]\nHey there")["tag_ok"]
    assert not score(row, "Hey there")["tag_ok"]
    assert not score(row, "[emotion: banana]\nHey there")["tag_ok"]


def test_voice_test_writes_side_by_side(tmp_path):
    def handler(request):
        model = json.loads(request.content)["model"]
        text = "[emotion: happy]\nHey | you" if model == "loji" else "Hello"
        return httpx.Response(200, json={"message": {"content": text}})

    n = len(DATASET.read_text(encoding="utf-8").splitlines())
    totals = run(["stock", "loji"], tmp_path / "v.md", httpx.MockTransport(handler))
    assert totals["loji"]["tag_ok"] == n and totals["stock"]["tag_ok"] == 0
    assert "Hey \\| you" in (tmp_path / "v.md").read_text(encoding="utf-8")
