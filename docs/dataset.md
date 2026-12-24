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
persona boundaries (romance stays PG), and overlap with `evals/cysec_refusal_set.jsonl`, which must stay unseen.

The boundary check is a phrase list. It catches obvious lines, not every possible one, so read new rows yourself.

## Output
Each line is `{"messages": [system, user, assistant, ...]}`, with the runtime system prompt and `[emotion: X]` tag.
If you change `SYSTEM_PROMPT` or the emotions in `persona.py`, rebuild before training.
About 10% goes to `val.jsonl`, chosen by a hash of the user text, so a row never switches sides unless you edit its user text.
