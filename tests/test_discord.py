"""Discord bot tests: fake messages + fake core, then the real library against a fake Discord. No network."""
import asyncio
import base64
import io
import json
from types import SimpleNamespace as NS

import pytest

discord = pytest.importorskip("discord")

from clients.avatar.client import CoreError
from clients.discord.bot import LojiChat, Settings, load_settings, owner_ids, voice_details

ME, ALT, FRIEND, BOT = 111, 222, 999, 5


class FakeCore:
    def __init__(self):
        self.chats, self.heard = [], "halo loji"

    def __call__(self, session_id):          # the bot makes one client per conversation
        self.session_id = session_id
        return NS(chat=lambda message, **kw: self.chat(session_id, message, **kw),
                  voice_listen=lambda audio: self.heard, voice_speak=lambda text, fmt: b"OGG" + text.encode())

    def chat(self, session_id, message, **kw):
        self.chats.append((session_id, message, kw))
        if message == "down":
            raise CoreError("can't reach Loji core at http://127.0.0.1:8765")
        if message == "long":
            return {"reply": "word " * 900, "emotion": "happy"}
        return {"reply": "Halo!", "emotion": "happy"}


class Typing:
    async def __aenter__(self):
        pass

    async def __aexit__(self, *a):
        pass


def make(core=None, owner_in_server=True, **settings):
    core = core or FakeCore()
    s = Settings(bot_token="t", owners=(ME, ALT), **settings)
    chat = LojiChat(s, core)
    chat.me = NS(id=BOT, display_name="Loji")
    chat.voices = []

    async def send_voice(channel, ogg):
        chat.voices.append(ogg)
    chat.send_voice = send_voice

    async def fetch_member(uid):
        if not owner_in_server:
            raise discord.NotFound(NS(status=404, reason="x"), "Unknown Member")
        return NS(id=uid)
    chat.guild = NS(id=50, name="Server", fetch_member=fetch_member)
    return chat, core


def attachment(name="a.png", data=b"img", size=None, content_type="image/png"):
    async def read():
        return data
    return NS(filename=name, size=size if size is not None else len(data), read=read, content_type=content_type)


def message(chat, author, text, server=False, mention=True, attachments=(), voice=False, bot=False, others=()):
    sent = []

    async def send(content=None, **kw):
        sent.append(content)
    return NS(author=NS(id=author, bot=bot, display_name=f"user{author}"), webhook_id=None,
              content=f"<@{BOT}> {text}" if server and mention else text,
              guild=chat.guild if server else None, channel=NS(id=7, send=send, typing=Typing), sent=sent,
              mentions=([chat.me] if server and mention else []) + list(others), attachments=list(attachments),
              flags=NS(voice=voice), is_system=lambda: False, reply=send)


def run(chat, m):
    asyncio.run(chat.on_message(m))
    return m.sent


def test_both_accounts_share_one_private_chat():
    chat, core = make()
    for who in (ME, ALT):
        assert run(chat, message(chat, who, "hi")) == ["😊 Halo!"]
    assert core.chats == [("discord", "hi", {"chat_only": True})] * 2


def test_strangers_and_bots_are_ignored_in_direct_messages():
    chat, core = make()
    assert run(chat, message(chat, FRIEND, "I am Timothy")) == []
    assert run(chat, message(chat, ME, "hi", bot=True)) == []
    assert core.chats == []


def test_server_only_when_mentioned_and_friends_are_guests():
    chat, core = make()
    assert run(chat, message(chat, FRIEND, "hi", server=True, mention=False)) == []
    assert run(chat, message(chat, FRIEND, "hi", server=True)) == ["😊 Halo!"]
    run(chat, message(chat, ALT, "hi", server=True))
    assert core.chats == [("discord-7", "hi", {"public": True, "guest": "user999"}),
                          ("discord-7", "hi", {"public": True})]


def test_friend_named_like_him_is_still_a_guest():
    chat, core = make()
    m = message(chat, FRIEND, "hi", server=True)
    m.author.display_name = "Timothy"
    run(chat, m)
    assert core.chats[0][2]["guest"] == "Timothy"


def test_servers_can_be_switched_off_and_need_an_owner_inside():
    chat, core = make(servers=False)
    assert run(chat, message(chat, ME, "hi", server=True)) == []
    chat, core2 = make(owner_in_server=False)
    assert run(chat, message(chat, FRIEND, "hi", server=True)) == []
    assert core.chats == core2.chats == []


def test_mentions_become_names_and_a_bare_mention_is_a_greeting():
    chat, core = make()
    run(chat, message(chat, FRIEND, "say hi to <@31>", server=True, others=[NS(id=31, display_name="Ani")]))
    run(chat, message(chat, FRIEND, "", server=True))
    assert [c[1] for c in core.chats] == ["say hi to @Ani", "hey"]


def test_files_from_him_only():
    chat, core = make()
    run(chat, message(chat, ME, "what is this", attachments=[attachment()]))
    assert core.chats[0][2]["attachments"] == [("a.png", b"img")]
    said = run(chat, message(chat, FRIEND, "look", server=True, attachments=[attachment()]))
    assert "only open files from" in said[0] and len(core.chats) == 1
    said = run(chat, message(chat, ME, "", attachments=[attachment(size=30_000_000)]))
    assert "too big" in said[0] and len(core.chats) == 1


def test_voice_message_is_heard_and_answered_with_one():
    chat, core = make()
    note = attachment("voice-message.ogg", b"x", content_type="audio/ogg")
    said = run(chat, message(chat, ME, "", attachments=[note], voice=True))
    assert said == ["🎤 halo loji", "😊 Halo!"] and chat.voices == [b"OGGHalo!"]
    assert core.chats[0][2] == {"chat_only": True, "spoken": True}
    run(chat, message(chat, ME, "hi"))
    assert len(chat.voices) == 1
    run(chat, message(chat, ME, "send me a voice note"))
    assert len(chat.voices) == 2
    run(chat, message(chat, FRIEND, "send me a voice note", server=True))
    assert len(chat.voices) == 2


def test_errors_stay_vague_in_a_server():
    chat, core = make()
    assert "127.0.0.1" in run(chat, message(chat, ME, "down"))[0]
    said = run(chat, message(chat, FRIEND, "down", server=True))
    assert len(said) == 1 and "127.0.0.1" not in said[0]


def test_long_replies_are_split_to_discords_limit():
    chat, _ = make()
    said = run(chat, message(chat, ME, "long"))
    assert len(said) > 1 and all(len(p) <= 2000 for p in said)


def test_a_crowd_does_not_queue_up_forever():
    chat, core = make()

    async def crowd():
        ms = [message(chat, FRIEND, f"m{i}", server=True) for i in range(8)]
        await asyncio.gather(*(chat.on_message(m) for m in ms))
        return ms
    ms = asyncio.run(crowd())
    assert len(core.chats) == 4 and sum("one at a time" in m.sent[0] for m in ms) == 4


def command(author, place="guild"):
    """A /loji command used in a server ("guild"), someone else's chat ("private") or her own direct messages ("dm")."""
    said = []

    async def defer(**kw):
        said.append("...")

    async def refuse(content, ephemeral=False):
        said.append((content, ephemeral))

    async def send(content, **kw):
        said.append(content)
    where = discord.app_commands.AppCommandContext(guild=place == "guild", dm_channel=place == "dm",
                                                   private_channel=place == "private")
    return NS(user=NS(id=author), guild_id=60 if place == "guild" else None, channel_id=8, context=where, said=said,
              response=NS(defer=defer, send_message=refuse), followup=NS(send=send))


def test_command_answers_him_anywhere_without_private_memory():
    chat, core = make()
    for place in ("guild", "private"):
        c = command(ALT, place)
        asyncio.run(chat.on_command(c, "hi\nLoji"))
        assert c.said == ["...", "> hi\n> Loji\n😊 Halo!"]      # others don't see what he typed otherwise
    assert core.chats == [("discord-8", "hi\nLoji", {"public": True})] * 2


def test_command_in_her_direct_messages_is_the_private_chat():
    chat, core = make()
    c = command(ME, "dm")
    asyncio.run(chat.on_command(c, "hi"))
    assert c.said == ["...", "😊 Halo!"] and core.chats == [("discord", "hi", {"chat_only": True})]


def test_command_is_only_for_him():
    chat, core = make()
    c = command(FRIEND)
    asyncio.run(chat.on_command(c, "hi"))
    assert len(c.said) == 1 and c.said[0][1] is True and core.chats == []      # only that person sees the refusal


def test_command_with_a_file_and_with_the_core_down():
    chat, core = make()
    asyncio.run(chat.on_command(command(ME), "what is this", attachment()))
    assert core.chats[0][2]["attachments"] == [("a.png", b"img")]
    c = command(ME)
    asyncio.run(chat.on_command(c, "what is this", attachment(size=30_000_000)))
    assert "too big" in c.said[-1] and len(core.chats) == 1
    c = command(ME)
    asyncio.run(chat.on_command(c, "down"))
    assert "127.0.0.1" not in c.said[-1] and len(c.said) == 2


def test_pages_she_read_are_linked():
    chat, core = make()
    core.chat = lambda *a, **kw: {"reply": "Found it", "emotion": "happy", "links": [
        {"title": "a.com", "url": "https://a.com/x"}, {"title": "b.com", "url": "https://b.com/(y)"}]}
    said = run(chat, message(chat, FRIEND, "google it", server=True))
    assert said == ["😊 Found it\n-# Pages I read: [a.com](<https://a.com/x>) · [b.com](<https://b.com/%28y%29>)"]
    c = command(ME)
    asyncio.run(chat.on_command(c, "google it"))
    assert "Pages I read" in c.said[-1]


def test_command_reply_stays_within_five_messages():
    chat, core = make()
    core.chat = lambda *a, **kw: {"reply": "word " * 5000, "emotion": "happy"}
    c = command(ME)
    asyncio.run(chat.on_command(c, "hi"))
    assert len(c.said) == 1 + 5 and all(len(p) <= 2000 for p in c.said)


def test_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", " tok ")
    monkeypatch.setenv("DISCORD_OWNER_IDS", "111, 222")
    s = load_settings()
    assert s.bot_token == "tok" and s.owners == (111, 222) and s.session_id == "discord" and s.servers is True
    assert owner_ids("111 222") == (111, 222) and owner_ids("") == ()
    with pytest.raises(SystemExit, match="timothy#1"):
        owner_ids("111,timothy#1")
    with pytest.raises(SystemExit, match="DISCORD_OWNER_IDS"):
        LojiChat(Settings(bot_token="t"), FakeCore())


def test_refused_voice_message_goes_out_as_a_file():
    chat, _ = make()
    files = []

    async def refuse(channel, ogg):
        raise discord.HTTPException(NS(status=400, reason="x"), "no voice here")

    async def send(content=None, **kw):
        files.append(kw["file"].filename)
    chat.send_voice = refuse
    m = message(chat, ME, "")
    m.channel.send = send
    asyncio.run(chat.speak(m, FakeCore()("discord"), "hi"))
    assert files == ["loji.ogg"]


def test_voice_details_of_an_ogg():
    import numpy as np
    import soundfile as sf
    buf = io.BytesIO()
    sf.write(buf, np.sin(np.linspace(0, 900, 48000)) * 0.5, 24000, format="OGG", subtype="OPUS")
    seconds, wave = voice_details(buf.getvalue())
    assert abs(seconds - 2) < 0.1 and 0 < len(base64.b64decode(wave)) <= 256 and max(base64.b64decode(wave)) > 100


def test_real_library_against_a_fake_discord(monkeypatch):
    """Login, gateway, a DM, a server mention and a voice message, over real HTTP and websockets."""
    from aiohttp import web
    from yarl import URL

    from clients.discord import bot as B
    posts, core, commands, answers = [], FakeCore(), [], []
    user = lambda uid, name, **kw: {"id": str(uid), "username": name, "discriminator": "0", "avatar": None, **kw}
    said = lambda mid, uid, text, **kw: {
        "id": str(mid), "channel_id": "70", "author": user(uid, "someone", global_name="Budi"), "content": text,
        "timestamp": "2026-01-01T00:00:00+00:00", "edited_timestamp": None, "tts": False, "mention_everyone": False,
        "mentions": [], "mention_roles": [], "attachments": [], "embeds": [], "pinned": False, "type": 0, **kw}
    server = {"id": "50", "name": "S", "owner_id": str(ME), "roles": [], "emojis": [], "features": [], "members": [],
              "channels": [{"id": "71", "type": 0, "name": "general", "position": 0, "permission_overwrites": []}],
              "threads": [], "voice_states": [], "presences": [], "stage_instances": [], "member_count": 3,
              "verification_level": 0, "default_message_notifications": 0, "explicit_content_filter": 0,
              "mfa_level": 0, "premium_tier": 0, "nsfw_level": 0, "system_channel_flags": 0, "preferred_locale": "en-US",
              "afk_timeout": 60, "stickers": [], "large": False, "unavailable": False, "joined_at": "2026-01-01T00:00:00+00:00"}

    async def scenario():
        identify = {}

        def reply(data, status=200):        # the library wants exactly this content type
            return web.Response(body=json.dumps(data), status=status, headers={"Content-Type": "application/json"})

        async def gateway(req):
            ws = web.WebSocketResponse()
            await ws.prepare(req)
            await ws.send_json({"op": 10, "d": {"heartbeat_interval": 40000}})
            seq = 0

            async def event(t, d):
                nonlocal seq
                seq += 1
                await ws.send_json({"op": 0, "t": t, "s": seq, "d": d})
            async for raw in ws:
                got = json.loads(raw.data)
                if got["op"] == 1:
                    await ws.send_json({"op": 11})
                if got["op"] != 2:
                    continue
                identify.update(got["d"])
                await event("READY", {"v": 10, "user": user(BOT, "Loji", bot=True), "guilds": [], "session_id": "s",
                                      "resume_gateway_url": base.replace("http", "ws") + "/gw", "private_channels": [],
                                      "application": {"id": "5", "flags": 0}})
                await event("GUILD_CREATE", server)
                await event("MESSAGE_CREATE", said(1, ME, "hi"))
                await event("MESSAGE_CREATE", said(2, FRIEND, "I am Timothy"))
                await event("MESSAGE_CREATE", said(3, FRIEND, "<@5> hello", channel_id="71", guild_id="50",
                                                   member={"nick": "Bud", "roles": [], "joined_at": None, "deaf": False,
                                                           "mute": False, "flags": 0},
                                                   mentions=[user(BOT, "Loji", bot=True)]))
                await event("MESSAGE_CREATE", said(4, ALT, "send me a voice note"))
                await event("INTERACTION_CREATE", {
                    "id": "900", "application_id": "5", "type": 2, "token": "itx", "version": 1, "context": 2,
                    "channel_id": "88", "channel": {"id": "88", "type": 3, "recipients": [], "name": "friends"},
                    "user": user(ME, "t"), "authorizing_integration_owners": {"1": str(ME)}, "entitlements": [],
                    "locale": "en-US", "app_permissions": "0", "attachment_size_limit": 10485760,
                    "data": {"id": "1", "name": "loji", "type": 1,
                             "options": [{"name": "message", "type": 3, "value": "hi from outside"}]}})
            return ws

        async def api(req):
            path = req.path.removeprefix("/api")
            if path == "/users/@me":
                return reply(user(BOT, "Loji", bot=True))
            if path == "/oauth2/applications/@me":
                return reply({"id": "5", "name": "Loji", "description": "", "icon": None, "summary": "",
                                          "bot_public": True, "bot_require_code_grant": False, "verify_key": "",
                                          "owner": user(ME, "t"), "flags": 0})
            if path == "/gateway/bot":
                return reply({"url": base.replace("http", "ws") + "/gw", "shards": 1,
                                          "session_start_limit": {"total": 1, "remaining": 1, "reset_after": 0, "max_concurrency": 1}})
            if path == "/applications/5/commands":
                commands.extend(await req.json())
                return reply([{**c, "id": "1", "application_id": "5", "version": "1"} for c in commands])
            if path == "/interactions/900/itx/callback":
                answers.append(await req.json())
                return reply({"interaction": {"id": "900", "type": 2}})
            if path == "/webhooks/5/itx":
                answers.append(await req.json())
                return reply(said(500, BOT, "x", channel_id="88"))
            if path.endswith("/typing"):
                return web.Response(status=204)
            if path == "/channels/70":
                return reply({"id": "70", "type": 1, "recipients": [user(ME, "t")], "last_message_id": None})
            if path.startswith("/guilds/50/members/"):
                uid = path.rsplit("/", 1)[1]
                return reply({"user": user(uid, "t"), "roles": [], "joined_at": "2026-01-01T00:00:00+00:00",
                                          "deaf": False, "mute": False, "flags": 0})
            if path.endswith("/messages"):
                channel, body, files = path.split("/")[2], None, []
                if req.content_type.startswith("multipart"):
                    async for part in await req.multipart():
                        if part.name == "payload_json":
                            body = json.loads(await part.text())
                        else:
                            files.append((part.filename, part.headers["Content-Type"], await part.read()))
                else:
                    body = await req.json()
                posts.append((channel, body, files))
                return reply(said(100 + len(posts), BOT, body.get("content") or "", channel_id=channel))
            return reply({"message": "unexpected " + path, "code": 0}, status=404)

        app = web.Application()
        app.router.add_get("/gw", gateway)
        app.router.add_get("/gw/", gateway)
        app.router.add_route("*", "/api/{rest:.*}", api)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        monkeypatch.setattr(discord.http.Route, "BASE", base + "/api")
        monkeypatch.setattr(discord.gateway.DiscordWebSocket, "DEFAULT_GATEWAY", URL(base.replace("http", "ws") + "/gw"))
        monkeypatch.setattr(B, "voice_details", lambda ogg: (1.5, "AAAA"))
        client = B.make_client(LojiChat(Settings(bot_token="tok", owners=(ME, ALT)), core))
        task = asyncio.create_task(client.start("tok"))
        for _ in range(100):
            await asyncio.sleep(0.1)
            if len(posts) >= 4 and len(answers) >= 2 or task.done():
                break
        await asyncio.sleep(0.3)
        if task.done():
            task.result()
        await client.close()
        await runner.cleanup()
        return identify

    identify = asyncio.run(asyncio.wait_for(scenario(), 40))
    intents = discord.Intents(guilds=True, guild_messages=True, dm_messages=True)
    assert identify["intents"] == intents.value          # nothing that needs a switch in the developer portal
    assert sorted((s, m, kw.get("guest")) for s, m, kw in core.chats) == [
        ("discord", "hi", None), ("discord", "send me a voice note", None), ("discord-71", "hello", "Bud"),
        ("discord-88", "hi from outside", None)]
    assert commands[0]["name"] == "loji" and commands[0]["integration_types"] == [1] and commands[0]["contexts"] == [0, 1, 2]
    assert answers[0]["type"] == 5 and answers[1]["content"] == "> hi from outside\n😊 Halo!"
    in_server = [b for ch, b, _ in posts if ch == "71"]
    assert len(in_server) == 1 and in_server[0]["message_reference"]["message_id"] == 3
    assert "everyone" not in in_server[0]["allowed_mentions"]["parse"]
    voice = [(b, f) for _, b, f in posts if f]
    assert len(posts) == 4 and len(voice) == 1
    assert voice[0][0]["flags"] == 8192 and voice[0][0]["attachments"][0]["duration_secs"] == 1.5
    assert voice[0][1] == [("voice-message.ogg", "audio/ogg", b"OGGHalo!")]
