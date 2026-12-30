# Control window

Double-click `Loji.cmd` in the Loji folder. **Add desktop shortcut** puts her red star on the desktop
that opens the same window. Opening it twice brings the first window to the front.

| Part | What the window runs | Running means |
|---|---|---|
| Model (Ollama) | `ollama serve` | Ollama answers on its port |
| Her library (PostgreSQL) | `pg_ctl start` on `data/postgres` | the server runs on its port |
| Web, PC and apps (Hermes) | `hermes gateway` | Hermes answers on its port |
| Loji core | `python -m loji` | the core answers `/health` |
| Chat window | `python -m clients.avatar` | the process exists |
| Telegram bot | `python -m clients.telegram` | the process exists |
| Discord bot | `python -m clients.discord` | the process exists |

- **Start Loji** starts everything that is set up, in the right order. Hermes is skipped while the
  internet switch is off, Telegram and Discord while `.env` has no token and user ID.
- Parts started in a terminal are recognised and never started twice. Their Stop button works too.
- **Stop Loji** stops every part and frees the GPU memory. Ollama itself keeps running if this
  window didn't start it.
- **Choose her apps** opens `apps.yaml`, the list of apps she may open ([apps.md](apps.md)).
- **What she remembers** lists what she saved about you, with a Forget button for each ([memory.md](memory.md)).
- **Her library** lists the documents she can search and opens their folder ([library.md](library.md)).
- **Let Loji use the internet, this PC and your apps**: when off, no message uses Hermes, whatever the
  client asks for (including `/tools on` in Telegram; on Discord it only turns web search off). It applies from the next message and is
  remembered in `data/switches.json`.
- **Read replies out loud in the chat window**: the same switch as Voice on/off there ([voice.md](voice.md)).
- Closing the window asks whether to stop Loji or leave it running.
- **Log** shows a part's output since the window last started it (`data/logs/`). A part started in a
  terminal logs to that terminal.

"Model is resting" is normal: Ollama unloads the model after 5 idle minutes, and the next reply
waits for it to load.

The picture is the same Loji as in the chat window. **Red line style** / **Colour style** switches both
windows at once (saved in `data/avatar.json`).
