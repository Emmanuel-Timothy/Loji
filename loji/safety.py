"""'Is this safe?': looks at a file, link, message, script or log that Timothy sent.

It only reads. Nothing is opened, run, visited, written to disk or sent anywhere. The findings come
from the rules below and from this PC's own antivirus, never from the model.
"""
from __future__ import annotations

import base64
import binascii
import email
import email.policy
import email.utils
import hashlib
import html
import io
import itertools
import re
import sys
import unicodedata
import zipfile
import zlib
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import PurePath
from urllib.parse import parse_qsl, unquote, urlsplit

from .report_language import translate

NOTE, SUSPICIOUS, DANGER = 0, 1, 2
MAX_TEXT = 400_000
MAX_LINKS = 40
MAX_INFLATED = 20 * 1024 * 1024


@dataclass(frozen=True)
class Finding:
    level: int
    text: str


@dataclass
class Report:
    what: str                              # shown as the subject, e.g. a file name
    findings: list[Finding] = field(default_factory=list)
    known_malware: bool = False            # the antivirus recognised it: don't even read it
    kind: str = "text"                     # text | link | file

    @property
    def level(self) -> int:
        worst = max((f.level for f in self.findings), default=NOTE)
        warnings = sum(f.level == SUSPICIOUS for f in self.findings)
        return DANGER if worst == DANGER or warnings >= 3 else worst

    def add(self, level: int, text: str) -> None:
        if all(f.text != text for f in self.findings):
            self.findings.append(Finding(level, text))

    def merge(self, other: "Report", prefix: str = "") -> None:
        for f in other.findings:
            if not any(mine.text.endswith(f.text) for mine in self.findings):
                self.add(f.level, prefix + f.text)
        self.known_malware |= other.known_malware

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Report":
        return cls(d["what"], [Finding(**f) for f in d["findings"]], d["known_malware"], d["kind"])


def _show(text: str, limit: int = 80) -> str:
    """Untrusted text, safe to put in a sentence and not clickable."""
    text = "".join(c if c.isprintable() else " " for c in text)
    text = re.sub(r"(?i)\bhttp(s?)://", r"hxxp\1://", " ".join(text.split()))
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _host(host: str) -> str:
    return _show(host, 70).replace(".", "[.]")


# ---- links ----------------------------------------------------------------------
# Well-known names that get imitated, and the addresses that really belong to them.
BRANDS = {
    "paypal": "paypal.com paypal.me paypalobjects.com", "microsoft": "microsoft.com microsoftonline.com office.com live.com",
    "outlook": "outlook.com office.com live.com microsoft.com", "office365": "office.com microsoft.com",
    "apple": "apple.com", "icloud": "icloud.com apple.com", "facebook": "facebook.com fb.com",
    "instagram": "instagram.com", "whatsapp": "whatsapp.com whatsapp.net", "telegram": "telegram.org telegram.me",
    "netflix": "netflix.com", "steam": "steampowered.com steamcommunity.com", "steamcommunity": "steamcommunity.com",
    "steampowered": "steampowered.com", "discord": "discord.com discord.gg discordapp.com", "github": "github.com github.io githubusercontent.com",
    "roblox": "roblox.com", "binance": "binance.com", "coinbase": "coinbase.com", "metamask": "metamask.io",
    "linkedin": "linkedin.com", "dropbox": "dropbox.com", "tiktok": "tiktok.com", "spotify": "spotify.com",
    "dhl": "dhl.com dhl.de", "fedex": "fedex.com", "tokopedia": "tokopedia.com tokopedia.link", "gojek": "gojek.com",
    "bukalapak": "bukalapak.com", "traveloka": "traveloka.com", "klikbca": "klikbca.com bca.co.id", "bca": "bca.co.id klikbca.com",
    "bri": "bri.co.id", "bni": "bni.co.id", "mandiri": "bankmandiri.co.id", "bankmandiri": "bankmandiri.co.id",
    "alipay": "alipay.com", "wechat": "wechat.com", "taobao": "taobao.com", "google": "", "amazon": "", "shopee": "",
}
OWN_COUNTRY_SITES = {"google", "amazon", "shopee"}          # google.co.id, amazon.de, ...
ORDINARY_WORDS = {"apple", "steam", "discord", "bri", "bni", "bca", "mandiri", "outlook", "telegram"}
DOUBLE_SUFFIX = re.compile(r"(?:co|com|go|gov|ac|edu|or|org|net|web|sch|my|biz|desa)\.[a-z]{2}$")
FREE_HOSTS = ("github.io", "gitlab.io", "vercel.app", "netlify.app", "web.app", "firebaseapp.com", "pages.dev", "workers.dev",
              "blogspot.com", "weebly.com", "wixsite.com", "glitch.me", "herokuapp.com", "000webhostapp.com", "r2.dev",
              "trycloudflare.com", "ngrok-free.app", "ngrok.io", "repl.co")
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "cutt.ly", "s.id", "rb.gy", "ow.ly", "t.ly", "shorturl.at",
              "rebrand.ly", "v.gd", "tiny.cc", "buff.ly", "bitly.com", "linktr.ee", "adf.ly", "dwz.cn", "suo.im"}
CHEAP_TLDS = set("top xyz tk ml ga cf gq icu click cam rest sbs cfd buzz monster lol quest bond zip mov work support country "
                 "stream download loan men date win bid vip cyou".split())
COMMON_TLDS = set("com net org io co id me app dev gg ly ai info biz edu gov ru cn uk de fr nl jp kr in us eu au sg my br ca "
                  "link site online shop store live tv cc pro page".split()) | (CHEAP_TLDS - {"zip", "mov", "date", "work", "support"})
LOGIN_WORDS = re.compile(r"log-?in|sign-?in|verif|secure|account|update|confirm|wallet|unlock|suspend|password|otp|bonus|gift|"
                         r"prize|claim|free|nitro|hadiah|undian|masuk|akun|blokir|登录|验证|领取", re.IGNORECASE)
# Letters of other alphabets that look like Latin ones. i, l and 1 all become l, on both sides of a comparison.
CONFUSABLE = str.maketrans({"а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y", "і": "i", "ѕ": "s", "ԁ": "d",
                            "ӏ": "l", "ј": "j", "һ": "h", "ԛ": "q", "ԝ": "w", "к": "k", "т": "t", "м": "m", "в": "b", "н": "h",
                            "α": "a", "ο": "o", "ρ": "p", "ν": "v", "κ": "k", "ε": "e", "τ": "t", "ɡ": "g", "ı": "i"})
LEET = str.maketrans("013457i", "oleastl")
PROGRAMS = set("exe msi scr com pif bat cmd ps1 psm1 vbs vbe js jse wsf wsh hta lnk jar apk reg chm iso img vhd vhdx cpl dll "
               "msix appx application url scf gadget msp xll".split())
HIDDEN_PROGRAMS = set("scr pif com vbs vbe js jse wsf wsh hta lnk iso img vhd vhdx cpl chm url scf xll jar".split())
DOCUMENTS = set("pdf doc docx xls xlsx ppt pptx txt rtf csv jpg jpeg png gif webp mp3 mp4 mov zip html htm".split())

LETTERS = {"", "txt", "eml", "html", "htm", "md", "rtf"}      # text files that may be a message to him

_URL_RE = re.compile(r"(?:https?|ftp)://[^\s<>\"'`）】」》，。]+", re.IGNORECASE)
_BARE_RE = re.compile(r"(?<![@\w./:=-])((?:[a-z0-9](?:[a-z0-9-]{0,62})\.)+([a-z]{2,10}))(?::\d+)?(/[^\s<>\"'`）】]*)?(?![\w@-])", re.IGNORECASE)
_ANCHOR_RE = re.compile(r"<a\b[^>]{0,1000}?\bhref\s*=\s*[\"']?([^\"'\s>]{1,2000})[^>]{0,1000}>(.{0,500}?)</a>", re.IGNORECASE | re.DOTALL)
_MD_LINK_RE = re.compile(r"\[([^\]\n]{1,200})\]\((https?://[^\s)]+)\)", re.IGNORECASE)


def refang(text: str) -> str:
    """hxxp://evil[.]com -> http://evil.com"""
    text = re.sub(r"\bhxxp(s?)(?=\s*:|\[:)", r"http\1", text, flags=re.IGNORECASE)
    return re.sub(r"\[\.\]|\(\.\)|\[dot\]", ".", text, flags=re.IGNORECASE).replace("[:]", ":").replace("[://]", "://")


def find_links(text: str) -> list[str]:
    text = refang(text)
    links = [u.rstrip(".,;:!?)]}*_") for u in _URL_RE.findall(text)]
    for m in _BARE_RE.finditer(_URL_RE.sub(" ", text)):
        if m[2].lower() in COMMON_TLDS:
            links.append(m[0].rstrip(".,;:!?)]}*_"))
    return list(dict.fromkeys(links))


def registered(host: str) -> str:
    """The part somebody had to register: login.x.co.id -> x.co.id. An approximation without the full suffix list."""
    parts = host.split(".")
    for h in FREE_HOSTS:
        if host.endswith("." + h):
            return ".".join(parts[-(h.count(".") + 2):])
    return ".".join(parts[-3:] if DOUBLE_SUFFIX.search(host) and len(parts) > 2 else parts[-2:])


def _skeleton(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).lower().translate(CONFUSABLE)
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    return s.translate(LEET).replace("rn", "m").replace("vv", "w")


def _one_letter_apart(a: str, b: str) -> bool:
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long = sorted((a, b), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def _owns(brand: str, reg: str) -> bool:
    label, _, suffix = reg.partition(".")
    if brand in OWN_COUNTRY_SITES:
        return label == brand and (suffix == "com" or len(suffix.split(".")[-1]) == 2)
    return reg in BRANDS[brand].split()


def _imitates(host: str, reg: str) -> tuple[str, bool] | None:
    """(brand, exact name used or drawn) when `host` borrows a well-known name it doesn't own."""
    if any(_owns(b, reg) for b in BRANDS):
        return None
    tokens = [t for t in re.split(r"[.\-_]", host) if t]
    own = reg.split(".")[0]
    for brand in sorted(BRANDS, key=len, reverse=True):
        if any(_skeleton(t) == _skeleton(brand) for t in tokens):
            return brand, True
        if len(brand) >= 6 and brand not in ORDINARY_WORDS and (_skeleton(brand) in _skeleton(own)):
            return brand, True
    for brand in BRANDS:
        if len(brand) >= 6 and _one_letter_apart(own, brand):
            return brand, False
    return None


def check_link(url: str, shown: str = "") -> Report:
    url = refang(url.strip())
    r = Report(_show(url, 100), kind="link")
    if re.match(r"\s*(javascript|data|vbscript)\s*:", url, re.IGNORECASE):
        r.add(DANGER, "This link runs code in your browser instead of opening a page.")
        return r
    try:
        parts = urlsplit(url if "://" in url else "https://" + url)
        host = (parts.hostname or "").rstrip(".")
    except ValueError:
        r.add(SUSPICIOUS, "This link is written in a broken way, which is sometimes done to get past filters.")
        return r
    if not host:
        return r
    try:
        host = ".".join(p.encode("ascii").decode("idna") if p.startswith("xn--") else p for p in host.split("."))
    except (UnicodeError, ValueError):
        pass
    reg = registered(host)
    name = _host(host)
    if parts.username is not None:
        r.add(DANGER, f"The part before the @ is a decoy. This link really goes to {name}.")
    if re.fullmatch(r"[\d.]+|0x[0-9a-f]+|[0-9a-f:]+", host) and "." in host or ":" in host:
        if not re.match(r"127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|::1$", host):
            r.add(SUSPICIOUS, f"It goes to a bare number address ({name}). Real companies use a name.")
        return r
    wordy = bool(LOGIN_WORDS.search(unquote(url)))
    cheap = host.rsplit(".", 1)[-1] in CHEAP_TLDS
    free = any(reg.endswith("." + h) for h in FREE_HOSTS)
    fake = _imitates(host, reg)
    if fake:
        brand, exact = fake
        drawn = not any(t == brand for t in re.split(r"[.\-_]", host)) and exact and brand not in host
        if drawn:
            r.add(DANGER, f"{name} is written to look like {brand}, but it isn't {brand}'s site.")
        elif not exact:
            r.add(SUSPICIOUS, f"{name} is one letter away from {brand}. Check the spelling.")
        else:
            r.add(DANGER if brand not in ORDINARY_WORDS and (wordy or cheap or free) or (wordy and (cheap or free)) else SUSPICIOUS,
                  f"It uses the name {brand}, but the site really belongs to {_host(reg)}, which I don't know as {brand}'s.")
    if not host.isascii():
        scripts = {unicodedata.name(c, "?").split()[0] for c in host if c.isalpha()}
        if len(scripts & {"LATIN", "CYRILLIC", "GREEK"}) > 1:
            r.add(DANGER, f"The address mixes letters from different alphabets to look like something else: {name}.")
        elif not scripts & {"CJK", "HIRAGANA", "KATAKANA", "HANGUL"}:
            r.add(SUSPICIOUS, f"The address has unusual letters: {name}.")
    if reg in SHORTENERS:
        r.add(SUSPICIOUS, f"{name} is a link shortener, so you can't see where it really goes.")
    if cheap:
        r.add(SUSPICIOUS if wordy or fake else NOTE, f"The ending .{host.rsplit('.', 1)[-1]} is cheap and often used for scam sites.")
    if free and wordy:
        r.add(SUSPICIOUS, f"It asks you to log in or claim something on free hosting ({_host(reg)}), where anyone can put up a page.")
    if parts.scheme == "http" and wordy and "://" in url:
        r.add(SUSPICIOUS, "It isn't encrypted (http, not https), so never type a password there.")
    ext = PurePath(unquote(parts.path)).suffix.lower().lstrip(".")
    if ext in PROGRAMS - {"com", "application", "url"}:
        r.add(SUSPICIOUS, f"It downloads a program (.{ext}).")
    if host.count(".") >= 5:
        r.add(SUSPICIOUS, f"It has many parts in front so the real owner is hard to see: {_host(reg)}.")
    for _, value in parse_qsl(parts.query):
        inner = re.match(r"https?://([^/?#\s]+)", value, re.IGNORECASE)
        if inner and registered(inner[1].split("@")[-1].split(":")[0].lower()) != reg:
            r.add(SUSPICIOUS, f"It passes you on to another site: {_host(inner[1])}.")
    text_host = re.fullmatch(r"\s*(?:https?://)?(?:[^/\s@]*@)?((?:[\w-]+\.)+[a-z]{2,})(?:[/?#:]\S*)?\s*", shown, re.IGNORECASE)
    if text_host and registered(text_host[1].lower()) != reg:
        r.add(DANGER, f"The text shows {_host(text_host[1])}, but the link goes to {_host(reg)}.")
    return r


# ---- messages, scripts and logs ----------------------------------------------------
_NOT = r"(?:never|don['’]?t|do not|not|jangan|tidak|nggak|gak|不要|别|切勿)"
_SECRETS = (r"(?:otp|one[- ]time (?:code|password|passcode)|verification code|security code|password|passcode|\bpin\b|cvv|"
            r"card number|seed phrase|recovery phrase|private key|kode (?:otp|verifikasi|rahasia)|kata sandi|nomor kartu|"
            r"验证码|密码|银行卡号|助记词)")
MESSAGE_RULES = [
    (SUSPICIOUS, "It asks for a password, code or card details. Real companies never ask for those in a message.",
     rf"\b(?:send|give|share|reply with|provide|enter|confirm|verify|tell (?:me|us)|submit|kirim\w*|berikan|masukkan|sebutkan|"
     rf"konfirmasi\w*|bagikan)\b[^.\n]{{0,60}}{_SECRETS}|(?:发送|提供|输入|告诉|回复)[^。\n]{{0,20}}{_SECRETS}"),
    (SUSPICIOUS, "It pushes you to hurry or threatens to close something. Pressure is a classic trick.",
     r"\b(?:within|in) (?:the next )?(?:\d+|one|two|24) ?(?:hours?|hrs?|minutes?)\b|\b(?:immediately|urgent(?:ly)?|act now|final (?:notice|warning)|"
     r"last chance)\b|\b(?:account|card|access|akun|rekening|kartu)\b[^.\n]{0,50}\b(?:suspend\w*|block\w*|lock\w*|clos\w*|terminat\w*|"
     r"limited|disabled|diblokir|dinonaktifkan|ditutup|dibekukan)\b|\b(?:segera|dalam (?:waktu )?\d+ jam)\b|(?:立即|马上|尽快|冻结|封号|\d小时内)"),
    (SUSPICIOUS, "It promises money, a prize or free things.",
     r"\b(?:you(?:['’]ve| have)? (?:won|been selected)|claim your (?:prize|reward|gift|refund)|lottery|free nitro|inheritance|"
     r"guaranteed (?:profit|return)s?|double your|selamat[^.\n]{0,40}(?:menang|terpilih|mendapat\w*)|pemenang|undian|hadiah)\b|(?:中奖|恭喜您|返利|稳赚)"),
    (SUSPICIOUS, "It asks for money in a way you can't get back: gift cards, crypto or a quick transfer.",
     r"\b(?:gift ?cards?|itunes card|google play card|western union|bitcoin|usdt|btc wallet)\b|\b(?:wire|transfer|send|lend|pinjam\w*|kirim\w*)\b"
     r"[^.\n]{0,40}\b(?:money|uang|duit|dana|rupiah|dollars?|usd|idr|pulsa)\b|(?:转账|汇款|借钱)"),
    (SUSPICIOUS, "Someone says they have a new number. Call the old one before you believe it.",
     r"\b(?:this is|it['’]?s) my new (?:number|phone)\b|\bnew number\b[^.\n]{0,60}\b(?:mom|mum|dad|phone (?:broke|is broken))\b|"
     r"\b(?:ini nomor baru|nomor baru (?:mama|papa|ibu|bapak|aku|saya))|(?:换号了|新号码)"),
    (SUSPICIOUS, "It wants you to install an app from a file. In Indonesia, wedding invitation and package .apk files steal bank codes.",
     r"\w\.apk\b"),
    (DANGER, "It tells you to paste something into the Run box or a terminal. That trick makes you run the malware yourself.",
     r"(?:win(?:dows)?(?: key)? ?\+ ?r|\brun (?:box|dialog)|powershell|\bterminal\b|command prompt)[\s\S]{0,200}(?:ctrl ?\+ ?v|\bpaste\b|\btempel\b|粘贴)"),
]
MESSAGE_RULES = [(lv, t, re.compile(p, re.IGNORECASE)) for lv, t, p in MESSAGE_RULES]

SCRIPT_RULES = [
    (DANGER, "It downloads something and runs it straight away.",
     r"\b(?:iex|invoke-expression)\b[\s\S]{0,200}(?:downloadstring|invoke-webrequest|\biwr\b|\birm\b|webclient|https?:)|"
     r"(?:downloadstring|\biwr\b|\birm\b|invoke-webrequest|invoke-restmethod)[^\n]{0,300}\|\s*(?:iex|invoke-expression)\b|"
     r"\b(?:curl|wget)\b[^\n|]{0,300}\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b|exec\s*\(\s*(?:requests\.get|urlopen|urllib)"),
    (DANGER, "It uses a Windows tool in a way that is known for loading malware (mshta, regsvr32, rundll32, certutil or bitsadmin).",
     r"\bmshta(?:\.exe)?\s+[\"']?(?:https?|javascript|vbscript):|\bregsvr32\b[^\n]{0,80}/i:http|\brundll32\b[^\n]{0,40}javascript:|"
     r"\bcertutil\b[^\n]{0,80}-(?:urlcache|decode)\b|\bbitsadmin\b[^\n]{0,80}/transfer"),
    (DANGER, "It turns off or bypasses your antivirus.",
     r"set-mppreference\b[^\n]{0,200}-disable\w+|add-mppreference\b[^\n]{0,200}-exclusion\w+|disableantispyware|"
     r"\b(?:sc|net)(?:\.exe)?\s+(?:stop|delete|config)\s+(?:windefend|mpssvc|wscsvc)"),
    (DANGER, "It deletes backups or restore points, like ransomware does.",
     r"vssadmin\b[^\n]{0,60}delete|wmic\s+shadowcopy\s+delete|wbadmin\s+delete|bcdedit\b[^\n]{0,80}recoveryenabled\s+no"),
    (DANGER, "It can wipe files or a whole disk.",
     r"\brm\s+-[a-z]*r[a-z]*f?[a-z]*\s+(?:--no-preserve-root\s+)?(?:/|~|\$home)\*?(?:\s|$)|\bformat\s+[a-z]:|\bdel\s+(?:/\w\s+)*[a-z]:\\\*?(?:\s|$)|"
     r"remove-item\b[^\n]{0,80}[a-z]:\\\*?[\"']?\s[^\n]{0,40}-recurse|\bdd\b[^\n]{0,80}of=/dev/(?:sd|nvme|disk)"),
    (DANGER, "It reads the passwords or cookies saved in your browser.",
     r"user data[\\/]+default[\\/]+(?:network[\\/]+)?(?:login data|cookies)|cryptunprotectdata[\s\S]{0,2000}(?:chrome|login data)|"
     r"(?:logins\.json|key4\.db)|discord[\\/]+local storage[\\/]+leveldb"),
    (SUSPICIOUS, "It sends data to a chat webhook or bot, a common way to steal things.",
     r"discord(?:app)?\.com/api/webhooks/|api\.telegram\.org/bot"),
    (SUSPICIOUS, "It makes itself start with Windows or on a schedule.",
     r"currentversion\\run(?:once)?\b|\bschtasks\b[^\n]{0,60}/create|register-scheduledtask|start menu\\programs\\startup|\bcrontab\s+-|"
     r"new-service\b|\bsc(?:\.exe)?\s+create\b"),
    (SUSPICIOUS, "It records keys, the screen or the clipboard.",
     r"getasynckeystate|setwindowshookex|pynput|keyboard\.(?:on_press|hook|record)|imagegrab\.grab|get-clipboard"),
    (SUSPICIOUS, "It hides its window or skips PowerShell's safety setting.",
     r"-w(?:indowstyle)?\s+(?:hidden|1)\b|-(?:ep|exec(?:utionpolicy)?)\s+bypass\b"),
    (SUSPICIOUS, "It builds its real code from scrambled text, so you can't read what it does.",
     r"(?:eval|exec)\s*\(\s*(?:atob|unescape|base64\.|zlib\.|marshal\.|compile\(|string\.fromcharcode|bytes\.fromhex)|"
     r"frombase64string\b[\s\S]{0,200}(?:\biex\b|invoke|assembly\]::load)|(?:\[char\]\s*\d+\s*\+?\s*){8,}|(?:\\x[0-9a-f]{2}){60,}"),
]
SCRIPT_RULES = [(lv, t, re.compile(p, re.IGNORECASE)) for lv, t, p in SCRIPT_RULES]
_ENCODED_RE = re.compile(r"-e(?:nc(?:odedcommand)?|c)?\s+[\"']?([A-Za-z0-9+/=]{24,})", re.IGNORECASE)

_FAILED_LOGIN = re.compile(r"(?:failed password for(?: invalid user)? \S+ from|authentication failure.*?rhost=|failed login.{0,60}?from|"
                           r"login failed.{0,60}?from)\s*([0-9a-f.:]{3,45})", re.IGNORECASE)
_GOOD_LOGIN = re.compile(r"accepted (?:password|publickey) for (\S+) from ([0-9a-f.:]{3,45})", re.IGNORECASE)
_WEB_ATTACK = re.compile(r"union(?:\s|\+|%20)+(?:all(?:\s|\+|%20)+)?select|(?:\.\./|\.\.%2f){2,}|/etc/passwd|%3cscript|<script|sqlmap|nikto|/\.env\b|"
                         r"/\.git/|/wp-login\.php|/xmlrpc\.php|\$\{jndi:|/phpmyadmin|/cgi-bin/", re.IGNORECASE)
_REQUEST = re.compile(r"\"(?:GET|POST|HEAD|PUT|DELETE|OPTIONS) \S+[^\"]*\"\s+(\d{3})")
_EVENT = re.compile(r"event ?id\D{0,12}(4625|4624|4720|4732|7045|4697|1102|104|1116|1117)\b", re.IGNORECASE)
EVENTS = {"4720": (SUSPICIOUS, "a new user account was created (event 4720)"),
          "4732": (SUSPICIOUS, "someone was added to a powerful group such as Administrators (event 4732)"),
          "7045": (SUSPICIOUS, "a new service was installed (event 7045)"), "4697": (SUSPICIOUS, "a new service was installed (event 4697)"),
          "1102": (DANGER, "the security log was cleared (event 1102), which attackers do to hide"),
          "104": (SUSPICIOUS, "a log was cleared (event 104)"),
          "1116": (DANGER, "Defender found malware (event 1116)"), "1117": (NOTE, "Defender acted on malware (event 1117)")}


def _check_log(text: str, r: Report) -> None:
    failed = Counter(_FAILED_LOGIN.findall(text))
    for ip, n in failed.most_common(3):
        if n >= 5:
            r.add(SUSPICIOUS, f"{n} failed logins from {_host(ip)}: someone is guessing passwords.")
    for user, ip in _GOOD_LOGIN.findall(text):
        if failed[ip] >= 5:
            r.add(DANGER, f"{_host(ip)} then logged in as {_show(user, 30)} after {failed[ip]} failures. Treat that account as broken into.")
    attacks = [line for line in text.splitlines() if _WEB_ATTACK.search(line) and _REQUEST.search(line)]
    if attacks:
        ok = sum(_REQUEST.search(line)[1].startswith("2") for line in attacks)
        r.add(SUSPICIOUS, f"{len(attacks)} web requests look like attack attempts"
                          + (f", and {ok} of them got a normal answer. Look at those first." if ok else ". None got a normal (2xx) answer."))
    events = Counter(_EVENT.findall(text))
    if events["4625"] >= 5:
        r.add(SUSPICIOUS, f"{events['4625']} failed Windows logins (event 4625).")
    for number, (level, meaning) in EVENTS.items():
        if events[number]:
            r.add(level, f"The log says {meaning}.")


def _check_script(text: str, r: Report, depth: int = 0) -> None:
    for level, meaning, pattern in SCRIPT_RULES:
        if pattern.search(text):
            r.add(level, meaning)
    for blob in _ENCODED_RE.findall(text)[:5]:
        try:
            inner = base64.b64decode(blob + "=" * (-len(blob) % 4)).decode("utf-16-le")
        except (binascii.Error, ValueError):
            continue
        if sum(c.isascii() and c.isprintable() for c in inner) < len(inner) * 0.8:
            continue
        r.add(SUSPICIOUS, f"It has a hidden command. Decoded, it says: {_show(inner, 160)}")
        if depth < 2:
            _check_script(inner, r, depth + 1)


def _check_email(text: str, r: Report) -> str:
    """Header checks, and the readable body when `text` is a raw email."""
    if not re.search(r"^(?:from|return-path|received|reply-to|authentication-results):", text[:20000], re.IGNORECASE | re.MULTILINE):
        return text
    try:
        m = email.message_from_string(text.lstrip(), policy=email.policy.default)
        head = {k: " ".join(str(v) for v in m.get_all(k, [])) for k in ("From", "Reply-To", "Authentication-Results")}
        name, sender = email.utils.parseaddr(head["From"])
        reply = email.utils.parseaddr(head["Reply-To"])[1]
        body = []
        for part in m.walk():
            if part.get_filename():
                r.merge(check_name(part.get_filename()), "Attached file: ")
            elif part.get_content_type() in ("text/plain", "text/html"):
                body.append(part.get_content())
    except Exception:     # hostile mail can break the parser in many ways; the raw text is still checked
        return text
    domain = registered(sender.rpartition("@")[2].lower())
    reply_domain = registered(reply.rpartition("@")[2].lower())
    if domain and reply_domain and domain != reply_domain:
        r.add(SUSPICIOUS, f"It comes from {_host(domain)}, but your answer would go to {_host(reply_domain)}.")
    if domain:
        shown = _skeleton(re.sub(r"\W+", " ", name))
        for brand in BRANDS:
            if len(brand) >= 5 and re.search(rf"\b{re.escape(_skeleton(brand))}\b", shown) and not _owns(brand, domain):
                r.add(DANGER if brand not in ORDINARY_WORDS else SUSPICIOUS,
                      f'The sender calls itself "{_show(name, 40)}" but writes from {_host(domain)}.')
                break
        else:
            r.merge(Report("", [f for f in check_link(domain).findings if f.level > NOTE]), "Sender's address: ")
    results = head["Authentication-Results"].lower()
    if "dmarc=fail" in results:
        r.add(DANGER, "The mail server says the sender is not who it claims to be (DMARC failed).")
    elif re.search(r"\b(?:spf|dkim)=(?:fail|softfail)", results):
        r.add(SUSPICIOUS, "The sender could not be verified (SPF or DKIM failed).")
    return "\n".join([str(m.get("Subject", "")), *body]) if body else text


def check_text(text: str, what: str = "the message", message: bool = True) -> Report:
    """A message, email, script or log. Links in it are checked too. `message`: somebody may have written it to him."""
    r = Report(what)
    text = _check_email(text[:MAX_TEXT], r)
    for level, meaning, pattern in MESSAGE_RULES if message else ():
        for m in pattern.finditer(text):
            if not re.search(rf"{_NOT}\W*(?:\w+\W+){{0,3}}$", text[max(0, m.start() - 40):m.start()], re.IGNORECASE):
                r.add(level, meaning)
                break
    _check_script(text, r)
    _check_log(text, r)
    links = [(html.unescape(u), re.sub(r"<[^>]+>", "", html.unescape(t))) for u, t in _ANCHOR_RE.findall(text)]
    links += [(u, t) for t, u in _MD_LINK_RE.findall(text)]
    links += [(u, "") for u in find_links(html.unescape(text)) if u not in {x for x, _ in links}]
    if len(links) > MAX_LINKS:
        r.add(NOTE, f"It has {len(links)} links. I checked the first {MAX_LINKS}.")
    for url, shown in links[:MAX_LINKS]:
        found = check_link(url, shown)
        if len(links) == 1 and not r.findings and what == "the message":
            r.what, r.kind = found.what, "link"
        r.merge(found)
    return r


# ---- files -----------------------------------------------------------------------
def check_name(name: str) -> Report:
    r = Report(_show(name))
    if re.search("[\u202a-\u202e\u2066-\u2069]", name):
        r.add(DANGER, "The file name has a hidden character that turns letters around, to hide what kind of file it is.")
    clean = re.sub("[\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "", name).strip().lower()
    parts = re.split(r"\s*\.\s*", PurePath(clean.replace("\\", "/")).name)
    ext = parts[-1] if len(parts) > 1 else ""
    if ext in PROGRAMS:
        if len(parts) > 2 and parts[-2] in DOCUMENTS:
            r.add(DANGER, f"It pretends to be a .{parts[-2]} file, but it's really a .{ext}, which runs when you open it.")
        elif ext == "apk":
            r.add(SUSPICIOUS, "It's an Android app from outside the Play Store. Apps like this, sent as invitations or package receipts, steal bank codes.")
        elif ext in HIDDEN_PROGRAMS:
            r.add(SUSPICIOUS, f"A .{ext} file runs or opens other things when you click it, and people rarely send one for a good reason.")
        else:
            r.add(NOTE, f"It's a .{ext}: opening it runs or changes things on your PC.")
    return r


def _amsi(name: str, data: bytes) -> bool | None:
    """Ask this PC's antivirus about bytes in memory. True = malware, None = no answer. Changes nothing."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import byref, c_int, c_ulong, c_void_p, c_wchar_p
    try:
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        amsi = ctypes.WinDLL("amsi.dll", winmode=0x800)       # from System32 only
    except OSError:
        return None
    amsi.AmsiInitialize.argtypes = [c_wchar_p, c_void_p]
    amsi.AmsiScanBuffer.argtypes = [c_void_p, c_void_p, c_ulong, c_wchar_p, c_void_p, c_void_p]
    amsi.AmsiUninitialize.argtypes = [c_void_p]
    amsi.AmsiUninitialize.restype = None
    context, result = c_void_p(), c_int(0)
    if amsi.AmsiInitialize("Loji", byref(context)) != 0:
        return None
    try:
        if amsi.AmsiScanBuffer(context, data, len(data), name, None, byref(result)) != 0:
            return None
    finally:
        amsi.AmsiUninitialize(context)
    return result.value >= 32768      # AMSI_RESULT_DETECTED


def _inflate(data: bytes) -> bytes:
    """A PDF's raw bytes plus its unpacked streams, so hidden actions show."""
    out, size = [data], 0
    view = memoryview(data)
    for m in itertools.islice(re.finditer(rb"(?<!end)stream\r?\n", data), 5000):
        try:
            piece = zlib.decompressobj().decompress(view[m.end():m.end() + 5_000_000], 2_000_000)
        except zlib.error:
            continue
        out.append(piece)
        size += len(piece)
        if size > MAX_INFLATED:
            break
    return re.sub(rb"#([0-9a-fA-F]{2})", lambda m: bytes([int(m[1], 16)]), b"\n".join(out))


def _check_pdf(data: bytes, r: Report) -> None:
    raw = _inflate(data)
    if re.search(rb"/Launch\b", raw):
        r.add(DANGER, "This PDF tries to start a program.")
    if re.search(rb"/(?:JavaScript|JS)\b", raw):
        r.add(SUSPICIOUS, "This PDF contains a script, which normal documents rarely need.")
    if re.search(rb"/EmbeddedFile\b", raw):
        r.add(SUSPICIOUS, "Another file is hidden inside this PDF.")
    if re.search(rb"/Encrypt\b", raw):
        r.add(NOTE, "The PDF is encrypted, so I can only see part of it.")
    links = dict.fromkeys(u.decode("latin-1") for u in re.findall(rb"/URI\s*\(((?:https?|ftp)[^)]{1,2000})\)", raw))
    for url in list(links)[:MAX_LINKS]:
        r.merge(check_link(url), "Link inside: ")


def _check_office(z: zipfile.ZipFile, names: set[str], r: Report) -> None:
    lower = {n.lower() for n in names}
    if any(n.endswith("vbaproject.bin") for n in lower):
        r.add(SUSPICIOUS, 'It contains macros, small programs inside the document. Never press "Enable content" unless you expected them.')
    if any("/macrosheets/" in n for n in lower):
        r.add(DANGER, "It uses old Excel 4 macros, which today are almost only used by malware.")
    if any("/embeddings/" in n and n.endswith(".bin") for n in lower):
        r.add(SUSPICIOUS, "Another object or file is packed inside this document.")
    budget = 50_000_000
    for n in names:
        wanted = n.lower().endswith(".rels") or n in ("word/document.xml", "xl/workbook.xml") or n.startswith("xl/externalLinks/")
        size = z.getinfo(n).file_size
        if not wanted or size > budget:
            if wanted:
                r.add(NOTE, "Part of the document was too big to check.")
            continue
        budget -= size
        if n.lower().endswith(".rels"):
            for tag in re.findall(r"<Relationship\b[^>]*>", z.read(n).decode("utf-8", "replace")):
                target = re.search(r'\bTarget="([^"]*)"', tag)
                if not target or not re.search(r'TargetMode="External"', tag):
                    continue
                url = html.unescape(target[1])
                if re.search(r'Type="[^"]*/(?:attachedTemplate|oleObject|frame|subDocument|externalLink)"', tag) and \
                        re.match(r"https?:|\\\\|file:|mhtml:", url, re.IGNORECASE):
                    r.add(DANGER, f"It loads something from outside as soon as you open it: {_show(url)}")
                elif re.match(r"https?:", url, re.IGNORECASE):
                    r.merge(check_link(url), "Link inside: ")
        elif n in ("word/document.xml", "xl/workbook.xml") or n.startswith("xl/externalLinks/"):
            body = re.sub(rb"<[^>]+>", b"", z.read(n))
            if re.search(rb"\bDDE(?:AUTO)?\s", body) or b"ddeLink" in z.read(n):
                r.add(DANGER, "It has a field that can start another program (DDE).")


def _check_zip(data: bytes, r: Report) -> None:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, NotImplementedError):
        r.add(NOTE, "It's a damaged or unusual zip, so I couldn't look inside.")
        return
    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        names = {i.filename for i in infos}
        if "[Content_Types].xml" in names:
            try:
                _check_office(z, names, r)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error):
                r.add(NOTE, "Part of the document couldn't be read.")
            return
        if "AndroidManifest.xml" in names:
            r.merge(check_name("file.apk"))
            return
        if any(i.flag_bits & 1 for i in infos):
            r.add(SUSPICIOUS, "The archive has a password. Scammers do that so antivirus can't look inside, and neither can I.")
        if sum(i.file_size for i in infos) > 1000 * max(len(data), 1):
            r.add(DANGER, "It unpacks to an enormous size, which can freeze a PC (a zip bomb).")
        inside = [n for n in names if n.lower().rsplit(".", 1)[-1] in PROGRAMS]
        for n in sorted(inside)[:5]:
            found = check_name(n)
            r.merge(Report("", [Finding(max(f.level, SUSPICIOUS), f.text) for f in found.findings]), f"Inside it, {_show(PurePath(n).name, 40)}: ")
        if len(inside) > 5:
            r.add(NOTE, f"It holds {len(inside)} programs or scripts in total.")


def check_file(name: str, data: bytes, scan=_amsi) -> Report:
    r = check_name(name)
    r.what, r.kind = _show(name), "file"
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    try:
        verdict = scan(name, data)
    except Exception:      # an antivirus problem must not stop the other checks
        verdict = None
    if verdict:
        r.known_malware = True
        r.add(DANGER, "Your antivirus recognises this as malware.")
    program = data[:2] == b"MZ" and b"PE\0\0" in data[:4096]
    if program and ext not in PROGRAMS | {"sys", "ocx", "drv", "efi", "mui", "pyd", "node"}:
        r.add(DANGER, "It's a Windows program with the wrong file name, so it's hiding what it is.")
    elif data[:4] == b"\x4c\x00\x00\x00" and data[4:8] == b"\x01\x14\x02\x00":
        r.add(DANGER if ext != "lnk" else SUSPICIOUS, "It's a shortcut that can start any command.")
    elif data[:4] == b"PK\x03\x04":
        _check_zip(data, r)
    elif data[:1024].lstrip().startswith(b"%PDF-"):
        _check_pdf(data, r)
    elif data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        if ext not in ("msi", "msp") and any(w.encode("utf-16-le") in data for w in ("_VBA_PROJECT", "Macros")):
            r.add(SUSPICIOUS, 'It contains macros, small programs inside the document. Never press "Enable content" unless you expected them.')
    elif data[:6] in (b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c"):
        r.add(NOTE, "I can't look inside this kind of archive.")
    elif not program:
        text = _as_text(data)
        if text:
            found = check_text(text, r.what, message=ext in LETTERS)
            r.merge(found)
            if ext in ("html", "htm", "shtml", "svg") and re.search(r"type\s*=\s*[\"']?password", text, re.IGNORECASE):
                r.add(DANGER, "It's a web page file with a password box. Sent as a file, that is almost always a fake login page.")
    if verdict is False:
        r.add(NOTE, "Your antivirus doesn't recognise it as malware.")
    elif verdict is None:
        r.add(NOTE, "I got no answer from your antivirus about this one.")
    if ext in PROGRAMS or program:
        r.add(NOTE, f"SHA-256, if you want to look it up on virustotal.com yourself: {hashlib.sha256(data).hexdigest()}")
    return r


def add_text(r: Report, text: str, picture: bool = False) -> None:
    """The words of a document or picture, read by the attachment code."""
    found = check_text(text, r.what)
    if picture:      # a screenshot: what it shows matters, not the picture file
        r.findings = [f for f in r.findings if f.level > NOTE]
        r.kind = "picture with links" if find_links(text) else "picture"
    r.merge(found)


def _as_text(data: bytes) -> str | None:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data[:MAX_TEXT * 2].decode("utf-16", "replace")
    head = data[:MAX_TEXT * 2]
    return None if b"\0" in head[:5000] else head.decode("utf-8", "replace")


# ---- the answer ------------------------------------------------------------------
_FOOD = re.compile(r"\b(?:eat|drink|cook|medicine|pill|swim|makan|dimakan|minum|diminum|obat)\b|吃|喝|药", re.IGNORECASE)
_WORDS = (r"(?:safe|legit(?:imate)?|scam|phish\w*|malicious|malware|virus(?:es)?|infected|fake|dangerous|suspicious|trust(?:ed|worthy)?|hacked)")
_ASKS_SAFE = re.compile(
    rf"\b(?:is|are|was|does|could|can|might|looks?|seems?|if|whether|think)\b[^.!\n]{{0,80}}\b{_WORDS}\b"
    rf"|^\W*(?:{_WORDS})\b[^\n]{{0,30}}[?]|\bsafe to (?:open|click|run|install|download|visit|use)\b"
    r"|\bshould i (?:click|open|trust|run|install|download|believe|answer|reply)\b"
    r"|\b(?:check|scan|inspect|analy[sz]e)\b[^.\n]{0,40}\b(?:safe\w*|virus\w*|malware|phishing|scam|threats?|suspicious|link|url)\b"
    r"|\b(?:ini|itu|nya|link\w*|file\w*|email\w*|pesan\w*|situs\w*|web\w*|apk)\b[^.!\n]{0,60}\b(?:aman|penipuan|penipu|phishing|virus|palsu|bahaya|"
    r"berbahaya|mencurigakan|scam|hoa(?:x|ks))\b|\baman (?:gak|nggak|ngga|ga|tidak|kah|untuk|buat|dibuka|diklik)\b|\bamankah\b"
    r"|\b(?:cek|periksa|scan)\b[^.\n]{0,40}\b(?:aman|virus|phishing|penipuan|link|berbahaya)\b"
    r"|安全吗|安不安全|是不是.{0,8}(?:诈骗|骗|病毒|钓鱼|假)|(?:是|算)(?:诈骗|钓鱼|病毒)吗|有(?:没有)?(?:病)?毒吗?|可疑吗|可信吗|能(?:点|打开|安装)吗|检查.{0,10}(?:链接|文件|病毒)",
    re.IGNORECASE)


_DEFINITION = re.compile(rf"\W*(?:what(?:['’]s| is| are| does)|how (?:do|does|can)|explain|apa itu|什么是) (?:an? )?(?:\w+ )?{_WORDS}\b", re.IGNORECASE)


def asks_if_safe(message: str) -> bool:
    # only the question itself: a pasted email may talk about safety too
    own = _URL_RE.sub(" ", refang(message))
    ends = own if len(own) <= 300 else own[:150] + "\n" + own[-150:]
    return bool(_ASKS_SAFE.search(ends) and not _FOOD.search(ends) and not _DEFINITION.match(ends))


def check_message(message: str) -> Report | None:
    """The check of what the message itself holds: links, or a pasted text. None when there is nothing to check."""
    r = check_text(message)
    if r.findings or find_links(message) or len(message) >= 160:
        return r
    return None


MARK = "🔎"      # starts every report the core writes
_REPORT = re.compile(r"(?:" + MARK + r"\s{0,3})?(?:Safety check, |PC checkup: |Cek keamanan, |Cek PC: |安全检查, |电脑检查: )")
_ASKS_FAKE = re.compile(r"scam|phish|legit|fraud|penipu|palsu|hoa[xk]|诈骗|钓鱼|骗", re.IGNORECASE)


def worth_showing(r: Report, message: str) -> bool:
    """Not for "is this safe to touch?" with a photo of a plant."""
    return r.kind != "picture" or r.level > NOTE or bool(_ASKS_FAKE.search(message))


def has_report(text: str) -> bool:
    return bool(_REPORT.search(text))


def own_words(text: str) -> str:
    """The model's text up to a report it made up. Real reports are added by the core afterwards."""
    return _REPORT.split(text)[0].strip()


_HEAD = {
    "English": ("Safety check", {DANGER: "⛔ Looks dangerous", SUSPICIOUS: "⚠️ Be careful", NOTE: "No warning signs found, but that doesn't prove it's safe"}),
    "Indonesian": ("Cek keamanan", {DANGER: "⛔ Kelihatannya berbahaya", SUSPICIOUS: "⚠️ Hati-hati", NOTE: "Tidak ada tanda bahaya, tapi itu belum bukti kalau aman"}),
    "Chinese": ("安全检查", {DANGER: "⛔ 看起来很危险", SUSPICIOUS: "⚠️ 要小心", NOTE: "没有发现危险迹象，但这不能证明它是安全的"}),
}
_ICONS = {DANGER: "⛔", SUSPICIOUS: "⚠️", NOTE: "•"}


def render_reports(reports: list[Report], language: str = "English", limit: int = 8) -> str:
    title, verdicts = _HEAD.get(language, _HEAD["English"])
    out = []
    for r in reports:
        found = sorted(r.findings, key=lambda f: -f.level)
        lines = [f"{MARK} {title}, {r.what}: {verdicts[r.level]}"]
        lines += [f"{_ICONS[f.level]} {translate(f.text, language)}" for f in found[:limit]]
        if len(found) > limit:
            lines.append("• " + translate(f"and {len(found) - limit} smaller things.", language))
        out.append("\n".join(lines))
    return "\n\n".join(out)


_REASSURING = re.compile(
    r"\b(?:is|it['’]?s|are|looks?|seems?|totally|completely|perfectly|absolutely|100%) (?:\w+ ){0,2}(?:safe|legit(?:imate)?|harmless|clean|secure|trustworthy|fine|okay|ok)\b"
    r"|\bsafe to \w+|\ball (?:good|clear|safe|clean)\b|\bnothing to worry\b|\bno (?:problems?|threats?|risks?|issues?)\b|\byou(?:['’]re| are) (?:\w+ )?(?:safe|secure|good|protected)\b"
    r"|\b(?:go ahead|feel free)\b|\baman (?:kok|aja|saja|banget|sekali|untuk|buat|dibuka|diklik)\b|\b(?:ini|itu|semua\w*|sudah|udah|pc\w*|komputer\w*|link\w*|file\w*) (?:\w+ )?aman\b"
    r"|(?:是|很|挺|都|完全)安全的?|没(?:有)?问题|放心", re.IGNORECASE)
_NEGATED = re.compile(r"\b(?:not|isn['’]?t|aren['’]?t|doesn['’]?t|don['’]?t|can['’]?t|never|no proof|tidak|nggak|ngga|gak|ga|bukan|belum|jangan)\b|不|没有?证明|别", re.IGNORECASE)
_SENTENCE = re.compile(r".+?(?:[.!?]+(?=\s|$)|[。！？]+|\n+|$)", re.DOTALL)


def without_wrong_numbers(text: str, report: str, ports_only: bool = False) -> str:
    """Leaves out sentences with a number the report doesn't have: she wrote port 33260 for 33060.
    `ports_only`: in a later message, where other numbers may be about something else."""
    known = set(re.findall(r"\d+", report))
    return "".join(s for s in _SENTENCE.findall(text) if set(re.findall(r"\d{2,}", s)) <= known
                   or ports_only and not re.search(r"\bports?\b|firewall|端口|防火墙", s, re.IGNORECASE)).strip()


def first_warning(report: str) -> str:
    return next((line for line in report.splitlines() if line.startswith(("⛔", "⚠️"))), "")


def without_promises(text: str) -> str:
    """The model's comment without a report of its own and without "it's safe": it can't know that."""
    text = own_words(text)
    return "".join(s for s in _SENTENCE.findall(text)
                   if not _REASSURING.search(s) or _NEGATED.search(re.sub(r"没(?:有)?问题", "", s))).strip()


_CAN_WAIT = re.compile(
    r"\bcan (?:\w+ )?wait\b|\b(?:not|isn['’]?t|aren['’]?t) (?:\w+ )?(?:urgent|serious|important|a big deal)\b|\b(?:do|fix|handle) (?:\w+ ){1,3}later\b"
    r"|\b(?:bisa|boleh|dapat) (?:\w+ )?(?:ditunda|menunggu|nanti|belakangan)\b|\b(?:tidak|nggak|ngga|gak|ga) (?:\w+ )?(?:mendesak|penting|darurat|serius)\b"
    r"|可以(?:先)?(?:等|放一放|以后|之后|晚点|稍后|过后)|不(?:着急|急|紧急|严重|重要)", re.IGNORECASE)


def without_downplaying(text: str, report: str) -> str:
    """Leaves out "the rest can wait" when the report has warnings: she said it about open admin rights."""
    if not first_warning(report):
        return text
    return "".join(s for s in _SENTENCE.findall(text) if not _CAN_WAIT.search(s)).strip()


_WHY = re.compile(r"\W*(?:(?:but|and|tapi|terus|lalu) )?(?:why|how come|kenapa|mengapa|knp)\b|^\W*(?:那)?为(?:什么|啥)", re.IGNORECASE)


def asks_why(message: str) -> bool:
    """"Why is it dangerous?" about the report above, which needs an answer and not the same report again."""
    return len(message) <= 200 and bool(_WHY.match(message))


_FIREWALL_OFF = re.compile(
    r"\b(?:turn(?:ing)? off|switch(?:ing)? off|disabl(?:e|ing)|matikan|mematikan|nonaktifkan)\b[^.\n]{0,60}\bfirewall|\bturn (?:the |your )?(?:windows )?firewall off\b"
    r"|(?:关闭|关掉|禁用)[^。\n]{0,30}防火墙|把[^。\n]{0,10}防火墙[^。\n]{0,6}(?:关|禁用)", re.IGNORECASE)


# the rules in the report are all inbound, and she can't change them: the check only looks
_MADE_UP = re.compile(r"\boutbound\b|出站|\b(?:beri(?:kan)?|kasih|izinkan) (?:aku|saya)\b[^.\n]{0,20}\b(?:akses|izin)|\b(?:give|grant|allow) me\b[^.\n]{0,20}\baccess\b"
                      r"|(?:给|授予)我[^。\n]{0,10}(?:权限|访问)", re.IGNORECASE)


def wrong_advice(text: str) -> bool:
    """She wrote "turn off firewall port 3306" where the report means one rule, sent him to the outbound rules,
    and asked for admin access."""
    return any(_MADE_UP.search(s) or _FIREWALL_OFF.search(s) and not re.search(r"\brules?\b|\baturan|规则", s, re.IGNORECASE)
               and not _NEGATED.search(s) for s in _SENTENCE.findall(text))
