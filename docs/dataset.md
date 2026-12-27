# Fine-tuning dataset (M7, step 1)

The rows are private, so they live in `data/training/` (git-ignored). Only the builder is in this repo.

```
data/training/
  src/*.txt               edit these
  loji_dataset_old.jsonl  the old Loji's dataset, never modified
  train.jsonl  val.jsonl  generated, do not edit
  old_vs_new.md           generated, old replies next to new ones
```

## Edit
```
### en banter
U: You're annoying.
L(playful): And you're dramatic. Look at us, perfect balance.
```
- Header: language (`en`, `id`, `zh`), then a category. Optional: `old=N` (row in the old dataset), `facts="fact one|fact two"` (goes into the system prompt as memory, `{user}` becomes your name).
- `L(...)` takes an emotion from `loji/persona.py`. More `U:`/`L():` pairs make a multi-turn chat.

## Build
```powershell
.\.venv\Scripts\python.exe -m training.build --check
.\.venv\Scripts\python.exe -m training.build --old data\training\loji_dataset_old.jsonl
```
Nothing is written if a check fails. It checks: turn order, emotion names, reply language, duplicates,
persona boundaries (romance stays PG), and overlap with the test prompts in `evals/`, which must stay unseen.

It also refuses habits of the stock model that this fine-tune should remove: asking what's on your mind, offering to
"help out", stock assistant lines, bringing up coffee, lists in chat, emoji, "P.S.", and claiming to have eaten or slept.
Rows from the old Loji (`old=N`) may keep some of these. Over the whole set, every emotion needs at least 3 replies and at most
35% of chat replies may end in a question.

These checks are phrase lists. They catch obvious lines, not every possible one, so read new rows yourself.
Small invented facts in particular can't be checked by a script.

## Output
Each line is one reply with the chat before it: `{"messages": [system, user, assistant, ...]}`, with the runtime
system prompt, `[emotion: X]` tag, and the reminder `loji/server.py` adds to the last message. About half of the chat
rows look like a turn with tools on. Rows in `gentle`, `comfort` and `emotional_support` never do, so they can't be paired with "be playful".
If you change `SYSTEM_PROMPT`, the reminders or the emotions in `persona.py`, rebuild before training.
About 10% goes to `val.jsonl`, chosen by a hash of the user text, so a row never switches sides unless you edit its user text.
