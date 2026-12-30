# Current news

When you bring up something recent ("omg Nvidia just announced new cards", "katanya timnas menang semalem"), Loji
looks it up by herself and reacts to what she found, with the site it is from. You don't have to ask her to search.

- Works in the chat window and on Telegram while the internet switch in the control window is on, and needs Hermes
  ([hermes-setup.md](hermes-setup.md)). Discord works differently, see below.
- With the switch off she says she can't check, instead of making something up.
- Your own news ("I got a new phone") isn't searched.

## On Discord
She searches there too, for you and for friends: by herself for something recent, and when somebody asks ("google it",
"research it and give me a report"). The core does that search, not Hermes, so nobody on Discord gets near the PC tools.
The model only reads the results, and the pages it was given are linked under the reply.

- The internet switch turns this off as well.
- The search service is [Tavily](https://docs.tavily.com/documentation/keyless), without an account. It is limited; if
  she often says she can't check, make a free key and put it in `.env` as `TAVILY_API_KEY`.
- When a search fails, the core says so itself ("too many searches just now"), so she can't make up an answer or an excuse.
- Only words from that chat are sent, never saved facts.
- Test it with the real model: `python -m evals.discord_test`.

## How it works (`loji/web.py`)
1. Before she answers, her main model sorts the message: news, a fact that changes (prices, weather, versions), or
   something that needs no web. For the first two it writes a short search.
2. That search goes to Hermes with your message, as the first thing to do.
3. Hermes reports which tools were used. If she answered without searching, she is asked once more.

The search words go to the search service that Hermes uses. They are told to leave out anything private.

Turn it off with `look_up_news: false` in `config.yaml` (`agent:`). She can still search when you ask.
Test it with the real model: `python -m evals.web_test`, and `--talk` for whole replies.
