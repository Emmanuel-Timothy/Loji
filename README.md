# Loji

Personal offline assistant. Core = FastAPI on localhost, model served by Ollama.
Clients (avatar, Telegram, LAN) are thin and all call `POST /chat`.

## Status
- M1 model runs locally: done (qwen3:8b, 100% GPU)
- M2 core API + SQLite history + persona: done
- M3 tools via Hermes Agent (web search, system info, confirm step): merged, setup in [docs/hermes-setup.md](docs/hermes-setup.md)
- Cysec refusal test + Heretic abliteration path: [docs/heretic.md](docs/heretic.md)
- M4 avatar window reading emotions from `/chat`: done, see [docs/avatar.md](docs/avatar.md)
- M5 Telegram bot (long polling, locked to your user ID, Approve/Deny buttons): this commit, see [docs/telegram.md](docs/telegram.md)
- Files and pictures from the chat window and Telegram: done, see [docs/files.md](docs/files.md)
- Discord bot, chat and web search only (your accounts in direct messages, friends in a server): see [docs/discord.md](docs/discord.md)
- Security checks, "is this safe?" and "check my PC" (look only): see [docs/security.md](docs/security.md)
- Control window (start, stop and watch every part): done, see [docs/control.md](docs/control.md)
- Library: she looks things up in your own documents (PostgreSQL + pgvector), see [docs/library.md](docs/library.md)
- Current news: she checks the web by herself when you bring up something recent, see [docs/web.md](docs/web.md)
- Voice, speaking and listening offline, hands-free if you like: see [docs/voice.md](docs/voice.md)
- Memory: she saves lasting facts about you by herself, see [docs/memory.md](docs/memory.md)
- M7 fine-tune: dataset [docs/dataset.md](docs/dataset.md), training and export [docs/finetune.md](docs/finetune.md)

## Layout
| File | What |
|---|---|
| `config.yaml` | model name, Ollama host, think on/off, context size, port, DB path |
| `loji/persona.py` | system prompt, emotion list, tag parsing |
| `loji/db.py` | SQLite: `messages` (history) and `facts` (long-term memory) |
| `loji/memory.py` | picks lasting facts out of chats, forgets on request ([docs/memory.md](docs/memory.md)) |
| `loji/llm.py` | Ollama client (native `/api/chat` for `think` + `num_ctx`) |
| `loji/attachments.py` | reads files and pictures sent with a message |
| `loji/web.py` | notices when a message needs the web |
| `loji/library.py`, `loji/postgres.py` | document search, and the PostgreSQL server it runs on |
| `loji/safety.py` | "is this safe?": rules for links, messages, scripts, logs and files |
| `loji/report_language.py` | the report lines in Indonesian and Chinese |
| `loji/checkup.py` | read-only PC security checkup |
| `loji/hermes.py` | Hermes Agent API client (Runs API, approvals) |
| `loji/sysinfo.py` | read-only system info MCP server for Hermes |
| `loji/apps.py`, `loji/winui.py` | open and use listed apps: MCP server for Hermes, and its Windows side |
| `apps.example.yaml` | starting point for your own app list, `apps.yaml` ([docs/apps.md](docs/apps.md)) |
| `loji/server.py` | FastAPI app |
| `loji/voice/` | speaking and listening on the CPU, model download |
| `clients/control/` | control window: start, stop and watch every part (`Loji.cmd`) |
| `loji/switches.py` | internet on/off switch, applied without a restart |
| `clients/avatar/` | Tkinter avatar: chat + animated face (`python -m clients.avatar`) |
| `clients/avatar/renderers/` | swappable art: `anime` and `redline` (F2 switches), `face` (simple), `sprites` (image per emotion) |
| `clients/telegram/` | Telegram bot: long polling, one allowed user (`python -m clients.telegram`) |
| `clients/discord/` | Discord bot: chat and web search (`python -m clients.discord`) |
| `evals/` | fixed cysec refusal test set + runner (`python -m evals.refusal_test`) |
| `scripts/heretic/` | Heretic config, PowerShell steps, LoRA merge for 16 GB RAM |
| `training/` | dataset builder (`training.build`) and QLoRA training (`training.train`) |
| `scripts/finetune/` | PowerShell steps: setup, train, export to Ollama |
| `tests/` | offline tests, Ollama mocked |

## API
| Method | Path | Body / query | Returns |
|---|---|---|---|
| GET | `/health` | | model, Ollama reachable, emotions |
| POST | `/chat` | `{"message": "...", "session_id": "default", "use_tools": null, "attachments": [{"name": "a.pdf", "data": "<base64>"}]}` (attachments optional) | `{"reply", "emotion", "session_id", "message_id", "used_tools", "pending_action", "sources"}` |
| GET | `/pending` | `?session_id=default` | actions waiting for approval |
| POST | `/chat/confirm` | `{"run_id": "...", "approve": true}` | the reply after the action ran (or was denied) |
| GET | `/history` | `?session_id=default&limit=50` | stored messages |
| DELETE | `/history` | `?session_id=default` | clears one session |
| | `/voice...` | speaking and listening, see [docs/voice.md](docs/voice.md) | |
| GET | `/library` | | documents, what she is reading now |
| POST | `/library/scan` | | look for new documents now |
| GET/POST | `/facts` | `{"fact": "..."}` | long-term facts (injected into the system prompt) |
| DELETE | `/facts/{id}` | | |

Emotions: `neutral happy excited warm playful curious thinking confused surprised concerned sad annoyed flustered shy sleepy bored scared`.
The model writes `[emotion: X]` first; the server strips it and returns `emotion` separately.

## Every day
Double-click `Loji.cmd` and press **Start Loji**. Details: [docs/control.md](docs/control.md).

## Setup (Windows PowerShell)
```powershell
git clone https://github.com/Emmanuel-Timothy/Loji.git
cd Loji
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m loji          # serves http://127.0.0.1:8765
```

## Verify M2 (second PowerShell window)
```powershell
irm http://127.0.0.1:8765/health
irm http://127.0.0.1:8765/chat -Method Post -ContentType "application/json" -Body '{"message":"Hi Loji, my favourite CTF category is forensics. Remember that."}'
# stop the server (Ctrl+C in window 1), start it again: .\.venv\Scripts\python.exe -m loji
irm http://127.0.0.1:8765/chat -Method Post -ContentType "application/json" -Body '{"message":"Apa kategori CTF favoritku?"}'
(irm http://127.0.0.1:8765/history).messages | Format-Table role, emotion, content -Wrap
```
Pass = after restart she answers "forensics" (in Indonesian) and `/history` shows both turns.

Chinese from PowerShell 5.1 needs UTF-8 bytes:
```powershell
$b = [Text.Encoding]::UTF8.GetBytes('{"message":"你好，你是谁？"}')
irm http://127.0.0.1:8765/chat -Method Post -ContentType "application/json; charset=utf-8" -Body $b
```

## Avatar (M4)
```powershell
.\.venv\Scripts\python.exe -m clients.avatar      # core must be running
```
F1 opens the emotion test panel. Details, sprite packs and the renderer interface: [docs/avatar.md](docs/avatar.md).

## Telegram (M5)
```powershell
.\.venv\Scripts\python.exe -m clients.telegram --whoami   # once: prints your Telegram user ID
.\.venv\Scripts\python.exe -m clients.telegram            # core must be running
```
BotFather steps and verification: [docs/telegram.md](docs/telegram.md).

## Discord
```powershell
.\.venv\Scripts\python.exe -m clients.discord             # core must be running
```
Setup and who can do what: [docs/discord.md](docs/discord.md).

## Tools (M3)
The switch in the control window turns tools on (Hermes) or off (plain Ollama, no internet) right away.
Until it is used, `agent.enabled` in `config.yaml` decides.
A client can override per message with `"use_tools": false`; it can't turn tools on while the switch is off.
If Hermes wants to run something dangerous, `/chat` returns `pending_action` and nothing runs
until `POST /chat/confirm`. New messages in that session get HTTP 409 until it is answered.

## Notes
- `think: false` in `config.yaml` turns off Qwen3 reasoning (faster). When on, reasoning is stored in the DB, never shown.
- `num_ctx: 16384` must match the `qwen3-loji-agent` tag that Hermes uses (see docs/hermes-setup.md). Check `ollama ps` shows 100% GPU.
- `.env` and `data/` are git-ignored.
