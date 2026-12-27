"""Turn a chat reply into things that can be said: clean text, in short pieces, each with a language."""
from __future__ import annotations

import re
import unicodedata

HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
# Common words that are not also words in the other language.
ID_WORDS = set("""aku kamu saya anda kita kami dia mereka yang dan di ke dari ini itu tidak nggak gak enggak bukan ada
adalah akan sudah udah belum bisa mau ingin untuk dengan apa siapa kapan kenapa mengapa bagaimana gimana mana juga
karena kalau jika tapi tetapi atau lagi saja aja banget sekali sangat lebih seperti jadi biar supaya dong sih kok nih
deh ya iya halo hai selamat pagi siang sore malam terima kasih makasih tolong maaf baik senang sayang kangen rindu
hari sekarang nanti besok kemarin punya buat bikin sama semua jangan harus boleh pasti mungkin masih cuma hanya
sampai jumpa kabar siapa nama kenal tanya bantuan mengerti ulangi bicara pelan jam berapa harganya lapar minum enak suka
semangat apa-apa tidur artinya
""".split())
EN_WORDS = set("""i you he she we they it's i'm you're the a an and of to in is are was were be been not don't can can't
will would could should want for with what who when why how where also because if but or just very more like so please
sorry thanks thank hello hi good morning night happy today now later tomorrow yesterday have has had do does did make
all must maybe still only my your our this that there here me it on at as from about let's okay yes no
""".split())
END = re.compile(r"(?<=[.!?…])[\"')\]”’]*\s+|(?<=[。！？])[”’」』）]*|\n+")
MAX_PIECE = 220
# Small models write "(speaking softly)" or "（用温柔的语气说）" into a reply that will be spoken, and pinyin
# after Chinese words, which the English voice can't read.
ASIDE = re.compile(r"[(（](?=[^()（）]{0,80}(?:[说說][)）]|语气|語氣|声音|聲音|\b(?:berbicara|suara|nada|dengan (?:pelan|lembut|jelas)|"
                   r"speaking|says?|softly|whisper\w*|voice|tone|giggl\w*)\b|[āǎēěīǐōǒūǔǖǘǚǜ]))[^()（）]{0,80}[)）]", re.I)
# "Voice note sent.": true, but odd to hear inside that voice note.
SENT = re.compile(r"(?:voice (?:note|message)|pesan suara|\bvn\b)s?\b.{0,20}\b(?:sent|terkirim|dikirim)\b|"
                  r"\bsen[dt]\w*\b.{0,20}\bvoice (?:note|message)|语音.{0,4}已?发(?:送|出)", re.I)


def clean(text: str) -> str:
    """Drop what sounds silly out loud: code, links, markdown, emoji."""
    text = re.sub(r"```.*?(```|\Z)", "\n", text, flags=re.S)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(🔎 [^\n]*)(?:\n[^\n]+)+", r"\1", text)      # a check's report (loji/safety.py): only its verdict
    text = re.sub(r"(h(?:tt|xx)ps?://|www\.)\S+", " ", text)
    text = re.sub(r"^[ \t]*(#{1,6}|>|[-*+•]|\d+[.)])\s+", "", text, flags=re.M)
    text = re.sub(r"^[ \t]*([-*_=][ \t]*){3,}$", "", text, flags=re.M)
    text = re.sub(r"[*`~|]+|(?<!\w)_+|_+(?!\w)", "", text)
    text = ASIDE.sub("", text)
    text = "".join(c for c in text if c == "\n" or c in "+=<>$€£¥" or
                   unicodedata.category(c) not in ("So", "Sk", "Cs", "Cn", "Co", "Cf", "Cc", "Me")
                   and not 0xFE00 <= ord(c) <= 0xFE0F)
    return "\n".join(re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in text.splitlines() if ln.strip())


def _lean(text: str) -> int:
    words = re.findall(r"[a-z']+", text.lower().replace("’", "'"))
    return sum(w in ID_WORDS for w in words) - sum(w in EN_WORDS for w in words)


def language(text: str, whole: str = "") -> str:
    """zh | id | en. A piece too short to tell follows the whole reply."""
    if HAN.search(text):
        return "zh"
    lean = _lean(text) or _lean(whole)
    return "id" if lean > 0 else "en"


def by_script(text: str) -> list[tuple[str, str]]:
    """Split a Chinese sentence around its other words: 我在用 Python 写代码 -> zh, en, zh."""
    latin = " ".join(re.findall(r"[A-Za-z'’]+", text))
    out: list[tuple[str, str]] = []
    for bit in re.split(r"([A-Za-z](?:[\w .'’+#&/-]*[\w+#])?)", text, flags=re.ASCII):
        if any(c.isalnum() for c in bit):
            out.append((bit.strip(), language(bit, latin) if re.match("[A-Za-z]", bit) else "zh"))
        elif out and bit.strip():               # punctuation belongs to what came before
            out[-1] = (out[-1][0] + bit.strip(), out[-1][1])
    return out


def _split_long(s: str) -> list[str]:
    out = []
    limit = MAX_PIECE // 3 if HAN.search(s) else MAX_PIECE
    while len(s) > limit:
        cut = max(s.rfind(p, limit // 3, limit) for p in ",;:，；：、")
        if cut < 0:
            cut = s.rfind(" ", limit // 3, limit)
        cut = limit if cut < 0 else cut + 1
        out.append(s[:cut].strip())
        s = s[cut:].strip()
    return out + [s] if s else out


def pieces(text: str) -> list[tuple[str, str]]:
    """[(sentence, language)], so the first one can play while the rest is still being made."""
    text = clean(text)
    sentences = [s for s in END.split(text) if s]
    sentences = [s for s in sentences if not (len(s) < 80 and SENT.search(s))] or sentences
    out: list[tuple[str, str]] = []
    for sentence in sentences:
        for s in _split_long(sentence.strip()):
            if not any(c.isalnum() for c in s):
                continue
            lang = language(s, text)
            # very short sentences sound choppy on their own
            if out and out[-1][1] == lang and len(out[-1][0]) < (8 if lang == "zh" else 25):
                out[-1] = (f"{out[-1][0]} {s}", lang)
            else:
                out.append((s, lang))
    return out
