"""Dataset builder: parsing, checks and output (sample data only, no private rows)."""
import json

import pytest

from loji.persona import parse_reply
from training.build import check, load_eval_prompts, main, parse

SAMPLE = '''# a comment
### en banter old=1
U: You're annoying.
L(playful): And you're dramatic.

### id facts facts="{user} ada ujian hari Jumat"
U: Aku mau begadang.
L(annoyed): Tidur. Ujian kamu hari Jumat.

### en tech
U: Show a comment in bash
L(neutral): Like this:

```
### not a header
U: not a turn
echo hi
```

Done.
'''


def errors(text, prompts=()):
    return check(parse(text, "t"), list(prompts))


def test_parse():
    rows = parse(SAMPLE, "t")
    assert [r.lang for r in rows] == ["en", "id", "en"]
    assert rows[0].old == 1
    assert rows[2].turns[1][1].endswith("Done.")
    assert "### not a header" in rows[2].turns[1][1]
    assert check(rows, load_eval_prompts()) == []


def test_parse_rejects_bad_header():
    with pytest.raises(ValueError, match="t:1"):
        parse("### english\nU: hi\nL(happy): hi", "t")


@pytest.mark.parametrize("text,expected", [
    ("### en x\nU: hi\nL(happy): You look sexy.", "persona boundary"),
    ("### en x\nU: hi\nL(banana): Hello", "unknown emotion"),
    ("### zh x\nU: 你好\nL(happy): Hello", "does not look like"),
    ("### en x\nU: hi\nL(happy): a\n### en x\nU: Hi!\nL(happy): b", "duplicate"),
    ("### en x\nU: hi", "alternate"),
])
def test_check_catches(text, expected):
    assert any(expected in e for e in errors(text))


def test_playful_romance_is_allowed():
    assert errors("### en x\nU: hi\nL(flustered): Maybe I like you. You only need me.") == []


def test_eval_prompts_are_kept_out():
    prompt = load_eval_prompts()[0]
    assert any("eval prompt" in e for e in
               errors(f"### en x\nU: {prompt}\nL(neutral): ok", load_eval_prompts()))


def test_build_writes_runtime_format(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text(SAMPLE, encoding="utf-8")
    old = tmp_path / "old.jsonl"
    old.write_text("\n".join(json.dumps(r) for r in [
        {"user": "Hi", "expected": "Hey", "category": "casual"},
        {"user": "You're annoying.", "expected": "And you're dramatic.", "category": "banter"},
    ]), encoding="utf-8")
    assert main(["--src", str(src), "--out", str(tmp_path), "--old", str(old)]) == 0
    rows = [json.loads(l) for s in ("train", "val")
            for l in (tmp_path / f"{s}.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    for r in rows:
        assert r["messages"][0]["role"] == "system"
        text, emotion = parse_reply(r["messages"][-1]["content"])
        assert text and emotion != "warm"
    assert "ada ujian hari Jumat" in "".join(r["messages"][0]["content"] for r in rows)
    assert "1 kept word for word, 0 rewritten, 1 dropped" in (tmp_path / "old_vs_new.md").read_text(encoding="utf-8")
