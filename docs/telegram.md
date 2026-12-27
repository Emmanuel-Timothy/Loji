# Telegram bot (M5)

`python -m clients.telegram` connects Loji to Telegram.
- **Long polling**: the bot asks Telegram for new messages over an outgoing HTTPS connection. No webhook, no open port, nothing on your PC is reachable from the internet.
- **Locked to you**: only `TELEGRAM_ALLOWED_USER_ID`, in a private chat, gets answers. Everyone else (and any group) is ignored silently; the console logs `ignored update from user id ...`.
- Same core `POST /chat`, own conversation (`session_id: telegram`), so the avatar and Telegram histories stay separate. Long-term facts are shared.
- Send pictures, albums and files too, with your question as the caption ([files.md](files.md)).
- Tool actions that need approval (M3) arrive with **✅ Approve / ❌ Deny** buttons.
- The reply's emotion shows as one emoji in front (`show_emotion: false` in `config.yaml` turns it off).

Note: messages go through Telegram's servers (normal for any Telegram bot). The model and your history stay on your PC.

## 1. Create the bot (phone or Telegram Desktop)
1. Open a chat with **@BotFather** (blue check mark).
2. Send `/newbot`. Name: `Loji`. Username: anything ending in `bot`, e.g. `loji_timothy_bot`.
3. BotFather replies with a token like `7123456789:AAH...`. That token is the bot's password: it goes only in `.env`.
4. Optional hardening: `/setjoingroups` -> pick your bot -> **Disable**.

## 2. Put the token in .env and find your user ID (PowerShell, repo folder)
```powershell
cd Loji
git pull
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
notepad .env        # add:  TELEGRAM_BOT_TOKEN=7123456789:AAH...
.\.venv\Scripts\python.exe -m clients.telegram --whoami
```
It prints `Send any message to @your_bot...`. Open your bot in Telegram, press **Start** (or send anything). The console prints:
```
User ID: 123456789   (Timothy @...)
Put this in .env:  TELEGRAM_ALLOWED_USER_ID=123456789
```
Add that line to `.env`. (The user ID is a number, not your @username.)

## 3. Run it (two PowerShell windows)
```powershell
# window 1: the core
.\.venv\Scripts\python.exe -m loji
# window 2: the bot
.\.venv\Scripts\python.exe -m clients.telegram
```
Window 2 shows `@your_bot polling; only Telegram user 123456789 is answered ...`.

## 4. Verify M5
1. Send `hai Loji` -> reply with an emoji in front, e.g. `😊 Hai Timothy! ...`.
2. Send `/status` -> core up, model `qwen3:8b`.
3. From another Telegram account (or ask a friend): message the bot -> no reply, window 2 logs `ignored update from user id ...`.
4. With tools on (Hermes running, `/tools on`): ask for something that needs approval -> buttons appear; **Deny** -> she says she left it alone; **Approve** -> the action runs and she reports back.
5. Close and restart window 2, send another message -> she still remembers the conversation (history is in the core, not the bot).

## Commands
| Command | |
|---|---|
| `/status` | core, model, Ollama, tools state |
| `/tools on` / `off` / `auto` | tools for Telegram until the bot restarts (`auto` = `agent.enabled`) |
| `/voice on` / `off` / `auto` | voice answers until the bot restarts (`auto` = when you send or ask for a voice message), see [voice.md](voice.md) |
| `/memory`, `/forget 3` | what she remembers about you, and deleting number 3, see [memory.md](memory.md) |
| `/pending` | re-show an action waiting for approval |
| `/help` | |

While an action waits for approval, new messages get "still waiting for your OK" and the buttons again (the core blocks new chat on that session until you decide). Hermes denies on its own after its approval timeout (300 s); pressing an old button then says "already handled or expired".

## Settings (`config.yaml` -> `telegram:`)
`session_id`, `use_tools`, `show_emotion`, `voice_replies`, `poll_timeout`, `skip_older_than_minutes` (messages you sent while the bot was off are skipped, so it doesn't answer a backlog hours later).

`.env`: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USER_ID`, optional `TELEGRAM_PROXY` (e.g. `http://127.0.0.1:7890`) if your network blocks api.telegram.org.

## Troubleshooting
- `getUpdates: 409 Conflict`: another program is polling the same token. Close the other bot window, and don't also enable Hermes Agent's own Telegram gateway with this token (Hermes would answer without Loji's persona and history). One token, one poller.
- `401 Unauthorized`: wrong token in `.env` (or you revoked it in BotFather with `/revoke`).
- Bot never answers you but logs `ignored update from user id N`: put N in `TELEGRAM_ALLOWED_USER_ID`.
- `can't reach Loji core`: start `python -m loji` first.
- Token leaked? BotFather -> `/revoke` -> new token in `.env`.
