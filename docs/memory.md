# Memory

Loji picks up lasting things about you from your chats (family, favourites, school, plans, where you live)
and uses them in later ones. The memory is shared by the chat window, Telegram and your own Discord direct messages.
Everything stays in `data/loji.db` on this PC.

## See and delete
- **Control window**: **What she remembers** lists everything, newest first, with a **Forget** button for each.
- **Telegram**: `/memory` lists it, `/forget 3` deletes number 3.
- **Ask her**: "what do you know about me?", or "forget that I like durian". She then says what she really deleted.
- API: `GET /facts`, `POST /facts {"fact": "..."}` to add one yourself, `DELETE /facts/{id}`.

Forgetting deletes the saved memory, not the chat itself. While the message is still among the last
`history_messages`, she can still read it there.

## How it works (`loji/memory.py`)
1. After her reply, your message waits in a small table. It survives a restart.
2. When the chat has been quiet for `learn_after_seconds`, the main model reads each waiting message and
   names the lasting facts in it. This happens on your PC, about a second or two per message.
3. The code checks each answer, because a small model invents things. The words it quotes must be in your
   message. If its sentence says more than you did, your own words are saved instead
   (`Timothy said: "..."`).
4. "On Friday" or "besok" is turned into the real date, so later she knows whether the exam is coming or over.
5. Before each reply a quick extra step picks the facts that fit your message (about half a second to a second),
   so she doesn't bring up your cat in every answer. The first message after a few hours also gets something
   that just happened or is about to, so she can ask how it went.
6. A newer fact replaces an older one she saved herself ("I moved to Bandung"). Facts you added yourself are never replaced.

Never saved: passwords and card numbers, how you feel right now, bad news, commands, jokes with her,
attached files, messages she checked for safety, anything said in a Discord server, and messages over 1000 characters (mostly pasted text).

## Settings (`config.yaml`, `memory:`)
| | |
|---|---|
| `learn` | `false` = she saves nothing by herself |
| `learn_after_seconds` | quiet time before she reads the new messages |
| `facts_in_prompt` | how many facts she looks through per message, the best fitting first |

Test with the real model, without touching her real memory: `python -m evals.memory_test`, and `--talk` for a conversation.
