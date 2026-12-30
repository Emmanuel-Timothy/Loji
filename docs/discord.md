# Discord bot

`python -m clients.discord` connects Loji to Discord. She can **chat and search the web** there, for you and for friends.
She can't use this PC from Discord: no PC status, no apps and no Approve buttons, whoever asks. The core enforces this
(`chat_only` and `public` in `POST /chat`). For control, use the chat window or Telegram.
Web search follows the internet switch in the control window ([web.md](web.md)). Long replies are sent as several messages.

| Who | Where | What they get |
|---|---|---|
| Your accounts (`DISCORD_OWNER_IDS`) | direct messages | private chat with everything she remembers about you, voice messages, pictures and files. Both accounts share one conversation. |
| Your accounts | in a server, when you @mention her or reply to her | the same Loji, but without your saved facts or private history, because friends read the answer |
| Your accounts | anywhere else, with `/loji` | the same as in a server: others can read the answer, so no saved facts or private history |
| Everyone else | in a server, when they @mention her or reply to her | text chat as a guest. She knows they aren't you, whatever their name is or whatever they claim. |
| Everyone else | direct messages | nothing, ignored silently |

- Everyone else gets a refusal only they can see when they try `/loji`.
- Accounts are told apart by user ID, never by name.
- She only answers in servers where one of your accounts is a member, so nobody can use her elsewhere.
- What is said in a server channel is one conversation per channel, stored in `data/loji.db` on this PC.
- The connection goes out from your PC. No open port, nothing reachable from the internet.
- Messages pass through Discord's servers, like any message there. The model and the history stay on this PC.

## Setup (once)
1. Open <https://discord.com/developers/applications>, create an application, and name it `Loji`.
2. On the **Bot** page press **Reset Token** and copy the token. It is the bot's password: it goes only in `.env`.
   Leave the **Privileged Gateway Intents** off, she doesn't need them.
3. Get the user ID of each of your two accounts: in Discord open **User Settings > Advanced**, turn on
   **Developer Mode**, then right-click your own name in a chat and choose **Copy User ID**.
4. In `.env`:
   ```
   DISCORD_BOT_TOKEN=the token from step 2
   DISCORD_OWNER_IDS=first account's ID,second account's ID
   ```
5. Install the new package: `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`
6. In the control window press **Start** next to Discord bot, then **Log**. Open the link after
   `Link to add her to a server:` and choose your server. You have to share a server with her before you can
   write her a direct message, so make one of your own if you don't have any.

Then write to her in a direct message, or `@Loji hello` in the server.

## Chat with her outside her server (once)
Discord lets you add an app to your own account. Then `/loji` works in other servers, group chats and direct
messages with friends, without adding her there.

1. In the developer portal open the **Installation** page and turn on **User Install** next to **Guild Install**,
   then **Save Changes**.
2. Stop and start the Discord bot in the control window, then open its **Log**.
3. Open the link after `Link to add her to your account` with each of your two accounts.

Then type `/loji` and your message, with a picture or file if you want. She answers in that chat, with your question
above it. She doesn't see the other messages there, only what you type into `/loji`, and your friends can't answer her
by mentioning her. Voice messages don't work through `/loji`. If a server doesn't allow external apps, only you see
her answer there.

## Settings (`config.yaml` -> `discord:`)
`session_id`, `servers` (false = direct messages only), `show_emotion`, `voice_replies` (auto, on, off).

`.env`: `DISCORD_BOT_TOKEN`, `DISCORD_OWNER_IDS`, optional `DISCORD_PROXY` (an HTTP proxy).

## Troubleshooting
- `Discord refused DISCORD_BOT_TOKEN`: press Reset Token again and put the new one in `.env`.
- She doesn't answer in a server: mention her (`@Loji`), or reply to her with the @ ping left on. Without that
  Discord doesn't give her the text.
- She ignores your own direct message: the log says `ignored a direct message from user id N`. Put N in `DISCORD_OWNER_IDS`.
- No `/loji` in the list: do the steps under "Chat with her outside her server", then restart Discord (Ctrl+R).
- She treats you as a guest: that account's ID is missing from `DISCORD_OWNER_IDS`. Restart the bot after changing it.
- "one at a time": four messages of guests are already waiting for an answer.
- Token leaked? **Reset Token**, then the new one in `.env`.
