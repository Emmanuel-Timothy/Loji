"""Dataset builder: parsing, checks and output (sample data only, no private rows)."""
import json

import pytest

from evals import personality_test
from loji.persona import EMOTIONS, parse_reply
from training import build
from training.build import check, check_balance, load_eval_prompts, main, parse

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


@pytest.mark.parametrize("reply,habit", [
    ("Not much. What's on your mind?", "on your mind"),
    ("I'm here to help out!", "call centre"),
    ("Easy. P.S. You owe me.", "P.S."),
    ("Nice 😊", "emoji"),
    ("I just ate lunch.", "claims a body"),
    ("You need coffee.", "coffee"),
    ("Options:\n- one\n- two", "list"),
])
def test_stock_habits_are_caught_except_in_old_rows(reply, habit):
    assert any("habit" in e and habit in e for e in errors(f"### en x\nU: hey you\nL(happy): {reply}"))
    if habit not in ("coffee", "list"):
        assert errors(f"### en x old=3\nU: hey you\nL(happy): {reply}") == []


def test_coffee_and_lists_are_fine_where_they_belong():
    assert errors("### en x\nU: tea or coffee?\nL(smug): Coffee, obviously.") == []
    assert errors("### en tech\nU: name two shells\nL(neutral): Two:\n- bash\n- zsh") == []


def test_balance():
    rows = parse("\n".join(f"### en x\nU: a{i}\nL({e}): Sure." for i, e in enumerate(EMOTIONS * 3)), "t")
    assert check_balance(rows) == []
    assert any("emotion happy" in e for e in check_balance([r for r in rows if r.turns[1][2] != "happy"]))
    asks = parse("### en x\nU: a\nL(happy): And you?", "t")
    assert any("question" in e for e in check_balance(asks))


def test_personality_prompts_are_kept_out_too():
    assert set(personality_test.PROMPTS + personality_test.CHECKS + personality_test.TALK) <= set(load_eval_prompts())


def test_one_example_per_reply_with_the_runtime_reminders():
    row = parse("### en gentle\nU: I failed my exam today, I feel terrible\nL(concerned): That hurts, {user}.\n"
                "U: thanks\nL(warm): Always.", "t")[0]
    first, second = row.examples("Loji", "Tim")
    assert [m["role"] for m in first] == ["system", "user", "assistant"]
    assert [m["role"] for m in second] == ["system", "user", "assistant", "user", "assistant"]
    assert "no teasing" in first[1]["content"] and "no teasing" in second[3]["content"]
    assert second[1]["content"] == "I failed my exam today, I feel terrible"    # history has no reminder
    assert first[2]["content"].endswith("That hurts, Tim.")


def test_half_of_the_chat_rows_look_like_tools_are_on():
    rows = parse("\n".join(f"### en banter\nU: hello {i}\nL(happy): Hey." for i in range(100)), "t")
    assert 30 < sum(r.with_tools for r in rows) < 70
    for r in rows:
        assert (r.examples("Loji", "Tim")[0][1]["content"] == r.user_text) is not r.with_tools
    assert not any(r.with_tools for r in parse(SAMPLE.replace("en banter", "en comfort"), "t") if r.category != "facts")


def test_build_writes_runtime_format(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "MIN_PER_EMOTION", 0)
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
