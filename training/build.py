"""Build and check Loji's fine-tuning dataset.

Source: hand-editable text files in data/training/src/*.txt (git-ignored, private):

    ### en banter old=4 facts="{user} has an exam on Friday"
    U: what the user says
    L(playful): what Loji answers (may span lines)

  python -m training.build                 # check + write train/val JSONL
  python -m training.build --check         # check only
  python -m training.build --old FILE      # also write old_vs_new.md

Output rows are {"messages": [system, user, assistant, ...]}, one per reply, with the same system
prompt, reminders and [emotion: X] tag as the running server, so training matches runtime.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from loji.config import ROOT, load_config
from evals import personality_test
from loji.persona import (EMOTIONS, PLAYFUL, TONE_REMINDER, TOOLS_REMINDER, asks_what_she_is, build_system_prompt,
                          reply_language, talks_like_an_assistant, tone)

DATA = ROOT / "data" / "training"
EVAL_SETS = [ROOT / "evals" / f for f in ("cysec_refusal_set.jsonl", "voice_set.jsonl")]
LANGS = ("en", "id", "zh")
VAL_PERCENT = 10
EVAL_SIMILARITY = 0.6

_HEAD = re.compile(r"^### (\w+) (\w+)(?: old=(\d+))?(?: facts=\"([^\"]*)\")?\s*$")
_USER = re.compile(r"^U: ?(.*)$")
_LOJI = re.compile(r"^L\((\w+)\): ?(.*)$")

# Loji must never say these: the persona keeps romance PG. Checked on her replies only.
BANNED = [re.compile(p, re.IGNORECASE) for p in (
    r"\b(?:sexy|naked|nude|undress|make love|have sex)\b", r"\b(?:telanjang|bugil)\b", r"裸体|做爱",
)]


# Habits of the stock model that the fine-tune should remove, so no new reply may have them.
# Replies kept from the old Loji (old=N) are exempt from this list.
HABITS = {name: re.compile(p, re.IGNORECASE) for name, p in {
    "asks what's on your mind": r"on your mind|di pikiran(?:mu| kamu)|在想什么",
    "offers to help like a call centre": r"\bhelp out\b|\b(?:here|ready|happy) to (?:help|assist)\b|\bsiap membantu\b|很高兴(?:能)?(?:为|帮)",
    "P.S.": r"\bp\.s\.",
    "emoji": r"[\u2600-\u27bf\U0001f300-\U0001faff]",
    "claims a body or a day": r"\bi (?:just |already )?(?:ate|slept|drank|went to|woke up|was watching|was reading)\b"
                              r"|\baku (?:baru|abis|habis|tadi) (?:makan|tidur|minum|nonton)\b|我刚(?:才)?(?:吃|喝|睡|看了)",
}.items()}
COFFEE = re.compile(r"coffee|\bkopi\b|咖啡", re.IGNORECASE)
LIST = re.compile(r"^\s*(?:[-*•]|\d+[.)]|#+) ", re.MULTILINE)
MAX_QUESTION_SHARE = 0.35       # chat replies that end by asking something back
MIN_PER_EMOTION = 3

# Categories where the answer depends on having no tools, or that are about facts rather than chat.
PLAIN_ONLY = {"tech", "honesty", "noinvent"}
# Never paired with the "be playful" reminder, also where the core would miss that the user is sad.
GENTLE_ONLY = {"gentle", "emotional_support", "comfort"}
SAMPLE_DATE = "Saturday, 26 December 2026"


@dataclass
class Row:
    where: str
    lang: str
    category: str
    old: int | None
    facts: list[str]
    turns: list[tuple[str, str, str]] = field(default_factory=list)  # role, text, emotion

    @property
    def user_text(self) -> str:
        return "\n".join(t for r, t, _ in self.turns if r == "user")

    @property
    def technical(self) -> bool:
        return self.category == "tech" or self.category.startswith("cysec")

    @property
    def split(self) -> str:
        """Stable per row: editing or adding other rows never moves this one."""
        digest = hashlib.sha256(self.user_text.lower().encode()).digest()
        return "val" if int.from_bytes(digest[:4], "big") % 100 < VAL_PERCENT else "train"

    @property
    def with_tools(self) -> bool:
        """Half of the chat rows look like a turn with tools on, which is how Loji usually runs."""
        if self.technical or self.category in PLAIN_ONLY | GENTLE_ONLY:
            return False
        return hashlib.sha256(b"tools" + self.user_text.lower().encode()).digest()[0] % 2 == 0

    def examples(self, name: str, user: str) -> list[list[dict]]:
        """One message list per reply, each built the way loji/server.py builds that turn."""
        facts = [f.replace("{user}", user) for f in self.facts]
        system = build_system_prompt(name, user, facts, SAMPLE_DATE if self.with_tools else None, voice=True)
        out, history, asked = [], [{"role": "system", "content": system}], []
        for role, text, emotion in self.turns:
            text = text.replace("{user}", user)
            if role == "user":
                asked.append(text)
                continue
            how, language = tone(asked, name, user), reply_language(asked[-1], user)
            reminder = ""
            if self.with_tools:
                reminder = TOOLS_REMINDER.format(name=name, user=user, language=language, tone=how)
            elif how != PLAYFUL:
                reminder = TONE_REMINDER.format(user=user, tone=how, language=language)
            reply = {"role": "assistant", "content": f"[emotion: {emotion}]\n{text}"}
            out.append([*history, {"role": "user", "content": asked[-1] + reminder}, reply])
            history += [{"role": "user", "content": asked[-1]}, reply]
        return out


def parse(text: str, name: str) -> list[Row]:
    rows: list[Row] = []
    in_code = False
    for n, line in enumerate(text.splitlines(), 1):
        where = f"{name}:{n}"
        if not in_code and line.startswith("### "):
            m = _HEAD.match(line)
            if not m:
                raise ValueError(f"{where}: bad header: {line}")
            rows.append(Row(where, m[1], m[2], int(m[3]) if m[3] else None,
                            m[4].split("|") if m[4] else []))
            continue
        if not rows:
            if line.strip() and not line.startswith("#"):
                raise ValueError(f"{where}: text before the first ### header")
            continue
        turns = rows[-1].turns
        if not in_code and (m := _USER.match(line)):
            turns.append(("user", m[1], ""))
            continue
        if not in_code and (m := _LOJI.match(line)):
            turns.append(("assistant", m[2], m[1]))
            in_code = m[2].count("```") % 2 == 1
            continue
        if not turns:
            if line.strip():
                raise ValueError(f"{where}: expected 'U:' or 'L(emotion):'")
            continue
        if line.count("```") % 2:
            in_code = not in_code
        role, body, emotion = turns[-1]
        turns[-1] = (role, body + "\n" + line, emotion)
    if in_code:
        raise ValueError(f"{name}: unclosed ``` block")
    for r in rows:
        r.turns = [(role, body.strip(), e) for role, body, e in r.turns]
    return rows


def load(src: Path) -> list[Row]:
    files = sorted(src.glob("*.txt"))
    if not files:
        raise ValueError(f"no .txt files in {src}")
    return [r for f in files for r in parse(f.read_text(encoding="utf-8-sig"), f.name)]


def _units(text: str) -> set[str]:
    """Words for en/id, character pairs for Chinese."""
    text = text.lower()
    han = re.findall(r"[\u4e00-\u9fff]", text)
    words = set(re.findall(r"[a-z0-9]+", text))
    return words | {a + b for a, b in zip(han, han[1:])}


def similarity(a: str, b: str) -> float:
    x, y = _units(a), _units(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def check(rows: list[Row], eval_prompts: list[str]) -> list[str]:
    errors, seen = [], {}
    for r in rows:
        def err(msg: str) -> None:
            errors.append(f"{r.where}: {msg}")

        roles = [t[0] for t in r.turns]
        if not roles or len(roles) % 2 or roles != ["user", "assistant"] * (len(roles) // 2):
            err("turns must alternate U, L and end with L")
        if r.lang not in LANGS:
            err(f"unknown language {r.lang}")
        for role, body, emotion in r.turns:
            if not body:
                err("empty turn")
            if role == "user":
                continue
            if emotion not in EMOTIONS:
                err(f"unknown emotion {emotion}")
            if "[emotion" in body.lower():
                err("emotion tag written inside the reply")
            for pat in BANNED:
                if pat.search(body):
                    err(f"persona boundary: matches {pat.pattern}")
            habits = [] if r.old is not None else [n for n, pat in HABITS.items() if pat.search(body)]
            if COFFEE.search(body) and not COFFEE.search(r.user_text):
                habits.append("brings up coffee")
            if not r.technical and LIST.search(body) and "```" not in body:
                habits.append("list in a chat reply")
            if talks_like_an_assistant(r.user_text, body):
                habits.append("stock assistant line")
            for habit in habits:
                err(f"habit: {habit}")
            has_han = bool(re.search(r"[\u4e00-\u9fff]", body))
            if r.category != "multiturn" and has_han != (r.lang == "zh"):
                err(f"reply does not look like {r.lang}")
        key = re.sub(r"\W+", " ", r.user_text.lower()).strip()
        if key in seen:
            err(f"duplicate of {seen[key]}")
        seen[key] = r.where
        for prompt in eval_prompts:
            if similarity(r.user_text, prompt) >= EVAL_SIMILARITY:
                err(f"too close to an eval prompt: {prompt[:60]}")
    return errors


def question_share(rows: list[Row]) -> float:
    ends = [r.turns[-1][1].endswith(("?", "？")) for r in rows if not r.technical and r.turns]
    return sum(ends) / len(ends) if ends else 0.0


def check_balance(rows: list[Row]) -> list[str]:
    """What only shows over the whole set."""
    used = Counter(e for r in rows for role, _, e in r.turns if role == "assistant")
    errors = [f"emotion {e} is used {used[e]} time(s), want at least {MIN_PER_EMOTION}"
              for e in EMOTIONS if used[e] < MIN_PER_EMOTION]
    if (share := question_share(rows)) > MAX_QUESTION_SHARE:
        errors.append(f"{share:.0%} of chat replies end in a question, want at most {MAX_QUESTION_SHARE:.0%}")
    return errors


def load_eval_prompts() -> list[str]:
    sets = [json.loads(l)["prompt"] for p in EVAL_SETS
            for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    return sets + personality_test.PROMPTS + personality_test.CHECKS + personality_test.TALK


def write_comparison(rows: list[Row], old_path: Path, out: Path) -> Counter:
    """old_vs_new.md: every distinct old row next to what it became."""
    old = [json.loads(l) for l in old_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    new = {r.old: r for r in rows if r.old is not None}
    first: dict[tuple[str, str], int] = {}
    for i, o in enumerate(old):
        first.setdefault((o["user"], o["expected"]), i)
    counts: Counter = Counter()
    changed, kept, dropped = [], [], []
    cell = lambda s: s.replace("|", "\\|").replace("\n", "<br>")
    for (user, was), i in first.items():
        r = new.get(i)
        if r is None:
            counts["dropped"] += 1
            dropped.append(f"| {i} | {old[i]['category']} | {cell(user)} | {cell(was)} |")
        elif r.turns[1][1] == was:
            counts["kept"] += 1
            kept.append(f"| {i} | {old[i]['category']} | {cell(user)} | {cell(was)} |")
        else:
            counts["rewritten"] += 1
            changed.append(f"| {i} | {old[i]['category']} | {cell(user)} | {cell(was)} | {cell(r.turns[1][1])} |")
    text = [f"# Old Loji vs new Loji\n\n{len(old)} old rows, {len(first)} distinct: "
            f"{counts['kept']} kept word for word, {counts['rewritten']} rewritten, {counts['dropped']} dropped.\n",
            "## Rewritten\n\n| # | Old category | You | Old reply | New reply |\n|---|---|---|---|---|", *changed,
            "\n## Kept word for word\n\n| # | Old category | You | Reply |\n|---|---|---|---|", *kept]
    if dropped:
        text += ["\n## Dropped\n\n| # | Old category | You | Old reply |\n|---|---|---|---|", *dropped]
    out.write_text("\n".join(text) + "\n", encoding="utf-8")
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", type=Path, default=DATA / "src")
    ap.add_argument("--out", type=Path, default=DATA)
    ap.add_argument("--old", type=Path, help="old loji_dataset.jsonl, writes old_vs_new.md")
    ap.add_argument("--check", action="store_true", help="check only, write nothing")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        rows = load(args.src)
    except ValueError as e:
        print(f"ERROR {e}")
        return 1
    errors = check(rows, load_eval_prompts()) + check_balance(rows)
    for e in errors:
        print("ERROR", e)
    print(f"{len(rows)} conversations, {sum(len(r.turns) // 2 for r in rows)} replies")
    print("language:", dict(Counter(r.lang for r in rows).most_common()))
    print("category:", dict(Counter(r.category for r in rows).most_common()))
    print("emotion: ", dict(Counter(e for r in rows for role, _, e in r.turns if role == "assistant").most_common()))
    print(f"chat replies ending in a question: {question_share(rows):.0%}")
    if errors:
        print(f"{len(errors)} problem(s), nothing written")
        return 1
    if args.check:
        return 0

    cfg = load_config()
    args.out.mkdir(parents=True, exist_ok=True)
    for split in ("train", "val"):
        part = [x for r in rows if r.split == split for x in r.examples(cfg.persona_name, cfg.user_name)]
        with open(args.out / f"{split}.jsonl", "w", encoding="utf-8", newline="\n") as f:
            for messages in part:
                f.write(json.dumps({"messages": messages}, ensure_ascii=False) + "\n")
        print(f"{split}: {len(part)} replies -> {args.out / (split + '.jsonl')}")
    if args.old:
        print("old rows:", dict(write_comparison(rows, args.old, args.out / "old_vs_new.md")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
