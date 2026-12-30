"""Loji Discord bot. Chat and web search only: she can't use the PC or its apps from here, whoever asks.

- Direct messages: only the accounts in DISCORD_OWNER_IDS are answered. Both share one private chat.
- In a server: she answers whoever @mentions her or replies to her. Accounts are told apart by user ID, never by
  name; everyone who isn't an owner is a guest. The core keeps saved facts and private history out of servers.
- /loji works for her owners wherever Discord lets them use apps added to their account: other servers, group
  chats, direct messages with friends. Others read those answers, so they count as public too.
- Connects outwards to Discord: no open port. Needs no privileged intents, because Discord always
  delivers the text of direct messages and of messages that mention the bot.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import io
import logging
import os
import re
import time
from dataclasses import dataclass, fields, replace
from pathlib import Path

import aiohttp
import discord
import yaml
from discord import app_commands
from discord.http import handle_message_parameters
from dotenv import load_dotenv

from clients.avatar.client import CoreError, LojiClient
from clients.telegram.bot import _SENT_RE, EMOJI, asks_for_voice, split_text

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger("loji.discord")

MAX_LEN = 1900                      # Discord allows 2000 characters per message
MAX_FILE = 20 * 1024 * 1024         # what the core reads (loji/attachments.py)
MAX_FILES = 10
MAX_FOLLOWUPS = 5                   # Discord's limit for one command where the bot isn't a member
MAX_WAITING = 4                     # messages of guests being answered or waiting, all servers together
MENTIONS = discord.AllowedMentions(everyone=False, users=False, roles=False, replied_user=True)
PERMISSIONS = discord.Permissions(view_channel=True, send_messages=True, send_messages_in_threads=True,
                                  read_message_history=True, attach_files=True, send_voice_messages=True)


@dataclass
class Settings:
    core_url: str = "http://127.0.0.1:8765"
    session_id: str = "discord"
    servers: bool = True
    show_emotion: bool = True
    voice_replies: str = "auto"     # auto = when you send or ask for a voice message | on | off
    owner_name: str = "Timothy"
    bot_token: str = ""
    owners: tuple[int, ...] = ()
    core_token: str = ""
    proxy: str = ""


def owner_ids(text: str) -> tuple[int, ...]:
    parts = [p for p in re.split(r"[,;\s]+", text) if p]
    for p in parts:
        if not (p.isascii() and p.isdigit()):
            raise SystemExit(f"DISCORD_OWNER_IDS in .env must be numbers with a comma between them, not '{p}'. "
                             "In Discord: Settings, Advanced, Developer Mode, then right-click yourself, Copy User ID.")
    return tuple(int(p) for p in parts)


def load_settings(path: str | Path | None = None) -> Settings:
    load_dotenv(ROOT / ".env")
    p = Path(path) if path else ROOT / "config.yaml"
    if not p.is_absolute():
        p = ROOT / p
    raw = (yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}) or {}
    own, srv = raw.get("discord") or {}, raw.get("server") or {}
    s = Settings()
    if srv:
        s.core_url = f"http://{srv.get('host', '127.0.0.1')}:{srv.get('port', 8765)}"
    s.owner_name = (raw.get("persona") or {}).get("user_name") or s.owner_name
    names = {f.name for f in fields(Settings)} - {"bot_token", "owners", "core_token", "proxy", "owner_name"}
    s = replace(s, **{k: v for k, v in own.items() if k in names and v is not None})
    return replace(s, bot_token=os.getenv("DISCORD_BOT_TOKEN", "").strip(),
                   owners=owner_ids(os.getenv("DISCORD_OWNER_IDS", "")),
                   core_token=os.getenv("LOJI_LAN_TOKEN", "").strip(),
                   proxy=os.getenv("DISCORD_PROXY", "").strip())


# -- voice messages ---------------------------------------------------------------
def voice_details(ogg: bytes) -> tuple[float, str]:
    """(seconds, waveform) that Discord wants with a voice message: up to 256 loudness bytes in base64."""
    import numpy as np
    import soundfile as sf
    sound, rate = sf.read(io.BytesIO(ogg), dtype="float32", always_2d=True)
    loud = np.abs(sound).max(axis=1)
    bars = np.array([part.max() for part in np.array_split(loud, min(256, max(1, len(loud) * 10 // rate)))])
    top = bars.max() or 1.0
    return len(sound) / rate, base64.b64encode((bars / top * 255).astype("uint8").tobytes()).decode("ascii")


class VoiceFile(discord.File):
    """discord.py can't send voice messages by itself; this adds the two fields they need."""

    def __init__(self, ogg: bytes, seconds: float, waveform: str):
        super().__init__(io.BytesIO(ogg), filename="voice-message.ogg")
        self.extra = {"duration_secs": seconds, "waveform": waveform}

    def to_dict(self, index: int) -> dict:
        return {**super().to_dict(index), **self.extra}


# -- the conversation -------------------------------------------------------------
class LojiChat:
    """What to do with a message. The connection itself is in make_client()."""

    def __init__(self, settings: Settings, core=None):
        if not settings.owners:
            raise SystemExit("DISCORD_OWNER_IDS is not set in .env, see docs/discord.md")
        self.s = settings
        self.core = core or (lambda session_id: LojiClient(settings.core_url, session_id, settings.core_token))
        choice = settings.voice_replies     # YAML reads a bare on/off as true/false
        self.voice = {True: "on", False: "off"}.get(choice, choice)
        self.me: discord.ClientUser | None = None
        self.waiting = 0
        self.known_servers: dict[int, tuple[bool, float]] = {}

    async def on_message(self, m: discord.Message) -> None:
        if self.me is None or m.author.bot or m.webhook_id or m.is_system():
            return
        owner = m.author.id in self.s.owners
        if m.guild is None:
            if owner:
                await self.answer(m, owner=True)
            else:
                log.info("ignored a direct message from user id %s", m.author.id)
            return
        if not self.s.servers or not any(u.id == self.me.id for u in m.mentions):
            return
        if not owner and not await self.owner_is_in(m.guild):
            log.info("ignored a mention in server %s: none of the owners is a member", m.guild.id)
            return
        if owner:
            await self.answer(m, owner=True)
            return
        if self.waiting >= MAX_WAITING:
            await self.send(m, "Whoa, one at a time! Ask me again in a moment.")
            return
        self.waiting += 1
        try:
            await self.answer(m, owner=False)
        finally:
            self.waiting -= 1

    async def owner_is_in(self, guild: discord.Guild) -> bool:
        """Anyone may be able to add the bot to a server, so strangers' servers get no answers."""
        known, until = self.known_servers.get(guild.id, (False, 0.0))
        if time.monotonic() < until:
            return known
        found = False
        for uid in self.s.owners:
            try:
                await guild.fetch_member(uid)
            except discord.NotFound:
                continue
            except discord.HTTPException as e:
                log.warning("couldn't check who is in server %s: %s", guild.id, e)
                return False
            found = True
            break
        self.known_servers[guild.id] = (found, time.monotonic() + 600)
        return found

    def text_of(self, m: discord.Message) -> str:
        """The message without her own mention, and with names instead of IDs for the others."""
        text = re.sub(rf"<@!?{self.me.id}>", "", m.content or "")
        for u in m.mentions:
            text = re.sub(rf"<@!?{u.id}>", lambda _: f"@{u.display_name}", text)
        return re.sub(r"[ \t]{2,}", " ", text).strip()

    async def answer(self, m: discord.Message, owner: bool) -> None:
        """Read the message, ask the core, send the reply."""
        text, private = self.text_of(m), m.guild is None
        core = self.core(self.s.session_id if private else f"{self.s.session_id}-{m.channel.id}")
        extra = {"chat_only": True} if private else {"public": True}
        if not owner:
            extra["guest"] = m.author.display_name
            if m.attachments:
                await self.send(m, f"I only open files from {self.s.owner_name}, sorry! Tell me in words instead?")
                return
        heard = False
        try:
            async with m.channel.typing():
                if m.attachments:
                    problem = self.too_much(m.attachments)
                    if problem:
                        await self.send(m, problem)
                        return
                    files = [(a.filename, await a.read()) for a in m.attachments]
                    if m.flags.voice:
                        text, heard = await asyncio.to_thread(core.voice_listen, files[0][1]), True
                        if not text:
                            await self.send(m, "I couldn't make out any words.")
                            return
                        await self.send(m, f"🎤 {text}")     # so you can see what she understood
                    else:
                        extra["attachments"] = files
                if not text and "attachments" not in extra:
                    if private:
                        await self.send(m, "I can read text, voice messages, pictures and files, "
                                           "but not this kind of message yet.")
                        return
                    text = "hey"                             # only her name
                speak = owner and (asks_for_voice(text) or self.voice == "on" or self.voice == "auto" and heard)
                if speak:
                    extra["spoken"] = True
                r = await asyncio.to_thread(core.chat, text, **extra)
        except CoreError as e:
            log.warning("%s", e)
            await self.send(m, f"⚠️ {e}" if private else "⚠️ My brain isn't answering right now. Try again later?")
            return
        except discord.HTTPException as e:
            log.warning("couldn't download: %s", e)
            await self.send(m, "⚠️ I couldn't download that from Discord. Try sending it again.")
            return
        reply = r.get("reply") or "..."
        if speak:                           # she likes to add "(voice note sent)"
            reply = _SENT_RE.sub("", reply).strip() or reply
        await self.send(m, self.with_emoji(r, reply))
        if speak:
            await self.speak(m, core, reply)

    def with_emoji(self, r: dict, reply: str) -> str:
        emoji = f"{EMOJI.get(r.get('emotion', ''), EMOJI['neutral'])} " if self.s.show_emotion else ""
        links = " · ".join(f"[{p['title']}](<{p['url'].replace('(', '%28').replace(')', '%29')}>)" 
                           for p in [p for p in r.get("links") or [] if len(p["url"]) <= 300][:3])
        return emoji + reply + (f"\n-# Pages I read: {links}" if links else "")

    async def on_command(self, itx: discord.Interaction, text: str, file: discord.Attachment | None = None) -> None:
        """/loji, which her owners can use in places she isn't a member of."""
        if itx.user.id not in self.s.owners:
            log.info("refused /loji from user id %s", itx.user.id)
            await itx.response.send_message(f"This command is only for {self.s.owner_name}, sorry!", ephemeral=True)
            return
        await itx.response.defer(thinking=True)         # Discord wants a sign within 3 seconds
        # Only her own direct messages are private. Anything else, or unclear, has other readers.
        private = itx.guild_id is None and itx.context.dm_channel and not itx.context.private_channel
        core = self.core(self.s.session_id if private else f"{self.s.session_id}-{itx.channel_id}")
        extra = {"chat_only": True} if private else {"public": True}
        try:
            reply = self.too_much([file]) if file else ""
            if not reply:
                if file:
                    extra["attachments"] = [(file.filename, await file.read())]
                r = await asyncio.to_thread(core.chat, text, **extra)
                reply = self.with_emoji(r, r.get("reply") or "...")
        except CoreError as e:
            log.warning("%s", e)
            reply = f"⚠️ {e}" if private else "⚠️ My brain isn't answering right now. Try again later?"
        except discord.HTTPException as e:
            log.warning("couldn't download: %s", e)
            reply = "⚠️ I couldn't download that from Discord. Try sending it again."
        if not private:         # the others can't see what was typed into the command
            asked = text if len(text) <= 300 else text[:300] + "..."
            reply = "\n".join(f"> {line}" for line in asked.splitlines()) + "\n" + reply
        for part in split_text(reply, MAX_LEN)[:MAX_FOLLOWUPS]:
            await itx.followup.send(part, allowed_mentions=MENTIONS, suppress_embeds=True)

    @staticmethod
    def too_much(files: list[discord.Attachment]) -> str:
        if len(files) > MAX_FILES:
            return f"That's a lot of files! I can take {MAX_FILES} at a time."
        big = next((a for a in files if a.size > MAX_FILE), None)
        return f"{big.filename} is too big for me. I can read files up to 20 MB." if big else ""

    async def send(self, m: discord.Message, text: str) -> None:
        for i, part in enumerate(split_text(text, MAX_LEN)):
            if m.guild is not None and i == 0:
                try:
                    await m.reply(part, allowed_mentions=MENTIONS, suppress_embeds=True)
                    continue
                except discord.HTTPException as e:
                    if e.status != 400:
                        raise
                    log.info("sending without a reply link, the question may be gone: %s", e)
            await m.channel.send(part, allowed_mentions=MENTIONS, suppress_embeds=True)

    async def speak(self, m: discord.Message, core, text: str) -> None:
        try:
            ogg = await asyncio.to_thread(core.voice_speak, text, fmt="ogg")
            if ogg:
                try:
                    await self.send_voice(m.channel, ogg)
                except discord.HTTPException as e:      # e.g. voice messages aren't allowed in this channel
                    log.warning("sending the voice message as a file: %s", e)
                    await m.channel.send(file=discord.File(io.BytesIO(ogg), filename="loji.ogg"))
        except (CoreError, discord.HTTPException, RuntimeError) as e:     # RuntimeError: unreadable sound
            log.warning("no voice message: %s", e)
            hint = ": press Get voice in the chat window on your PC first." if "installed yet" in str(e) else "."
            await self.send(m, f"⚠️ I couldn't make the voice message this time{hint}")

    async def send_voice(self, channel, ogg: bytes) -> None:
        seconds, waveform = await asyncio.to_thread(voice_details, ogg)
        with handle_message_parameters(file=VoiceFile(ogg, seconds, waveform),
                                       flags=discord.MessageFlags(voice=True)) as params:
            for part in params.multipart or []:
                if part.get("filename"):
                    part["content_type"] = "audio/ogg"      # without it Discord ignores the length and waveform
            await channel._state.http.send_message(channel.id, params=params)


# -- the connection ---------------------------------------------------------------
discord.VoiceClient.warn_nacl = discord.VoiceClient.warn_dave = False   # about live calls, which she doesn't do


def make_client(chat: LojiChat) -> discord.Client:
    client = discord.Client(intents=discord.Intents(guilds=True, guild_messages=True, dm_messages=True),
                            proxy=chat.s.proxy or None, allowed_mentions=MENTIONS)

    tree = app_commands.CommandTree(client)

    @tree.command(name="loji", description="Chat with Loji, wherever you are")
    @app_commands.describe(message="What you want to tell her", file="A picture or file for her to read")
    @app_commands.allowed_installs(guilds=False, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def loji(itx: discord.Interaction, message: app_commands.Range[str, 1, 2000],
                   file: discord.Attachment | None = None) -> None:
        try:
            await chat.on_command(itx, message, file)
        except discord.HTTPException as e:
            log.warning("couldn't answer /loji: %s", e)

    async def add_command() -> None:
        try:
            await tree.sync()
        except discord.HTTPException as e:
            log.warning("couldn't add the /loji command: %s. Is User Install on, on the Installation page of the "
                        "developer portal? See docs/discord.md", e)
    client.setup_hook = add_command

    @client.event
    async def on_ready() -> None:
        chat.me = client.user
        log.info("%s is on Discord. Direct messages only from user IDs %s; core %s", client.user,
                 ", ".join(map(str, chat.s.owners)), chat.s.core_url)
        log.info("Link to add her to a server: %s",
                 discord.utils.oauth_url(client.application_id, permissions=PERMISSIONS, scopes=("bot",)))
        log.info("Link to add her to your account, for /loji everywhere: %s&integration_type=1",
                 discord.utils.oauth_url(client.application_id, scopes=("applications.commands",)))

    @client.event
    async def on_message(m: discord.Message) -> None:
        chat.me = client.user
        try:
            await chat.on_message(m)
        except discord.HTTPException as e:
            log.warning("couldn't answer in channel %s: %s", m.channel.id, e)
        except Exception:
            log.exception("error handling a message")

    return client


async def run_forever(settings: Settings) -> None:
    chat, wait = LojiChat(settings), 5
    while True:         # the library reconnects by itself, except when the very first connection fails
        client = make_client(chat)
        try:
            async with client:
                await client.start(settings.bot_token)
            return
        except discord.LoginFailure:
            raise SystemExit("Discord refused DISCORD_BOT_TOKEN. Make a new one (Reset Token) and put it in .env.")
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError, discord.DiscordServerError,
                discord.GatewayNotFound) as e:
            wait = 5 if chat.me else wait
            log.warning("can't reach Discord (%s: %s), trying again in %d s", type(e).__name__, e, wait)
            await asyncio.sleep(wait)
            wait = min(wait * 2, 60)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Loji Discord bot (chat and web search)")
    ap.add_argument("--config", help="config.yaml path (default: repo config.yaml)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    s = load_settings(a.config)
    if not s.bot_token:
        raise SystemExit("DISCORD_BOT_TOKEN is not set in .env, see docs/discord.md")
    try:
        asyncio.run(run_forever(s))
    except KeyboardInterrupt:
        pass
