"""Checked Mandarin phrases for practice. Left to herself the 8B model teaches wrong ones ("rén xìng" for sorry)."""
from __future__ import annotations

import random
import re

# characters, pinyin, English, Indonesian
MANDARIN = [
    ("你好", "nǐ hǎo", "hello", "halo"),
    ("谢谢", "xièxie", "thank you", "terima kasih"),
    ("不客气", "bú kèqi", "you're welcome", "terima kasih kembali"),
    ("对不起", "duìbuqǐ", "I'm sorry", "aku minta maaf"),
    ("没关系", "méi guānxi", "it's okay", "tidak apa-apa"),
    ("再见", "zàijiàn", "goodbye", "sampai jumpa"),
    ("明天见", "míngtiān jiàn", "see you tomorrow", "sampai besok"),
    ("早上好", "zǎoshang hǎo", "good morning", "selamat pagi"),
    ("晚安", "wǎn'ān", "good night", "selamat tidur"),
    ("你好吗？", "nǐ hǎo ma", "how are you?", "apa kabar kamu?"),
    ("我很好", "wǒ hěn hǎo", "I'm fine", "aku baik-baik saja"),
    ("你叫什么名字？", "nǐ jiào shénme míngzi", "what's your name?", "siapa nama kamu?"),
    ("很高兴认识你", "hěn gāoxìng rènshi nǐ", "nice to meet you", "senang kenal sama kamu"),
    ("请问", "qǐngwèn", "excuse me, may I ask", "maaf, mau tanya"),
    ("我需要帮助", "wǒ xūyào bāngzhù", "I need help", "aku butuh bantuan kamu"),
    ("我听不懂", "wǒ tīng bu dǒng", "I don't understand", "aku tidak mengerti"),
    ("请再说一遍", "qǐng zài shuō yí biàn", "please say it again", "tolong ulangi lagi"),
    ("请说慢一点", "qǐng shuō màn yìdiǎn", "please speak slower", "tolong bicara lebih pelan"),
    ("现在几点？", "xiànzài jǐ diǎn", "what time is it now?", "sekarang jam berapa?"),
    ("多少钱？", "duōshao qián", "how much is it?", "ini berapa harganya?"),
    ("洗手间在哪里？", "xǐshǒujiān zài nǎlǐ", "where is the bathroom?", "di mana toiletnya?"),
    ("我饿了", "wǒ è le", "I'm hungry", "aku lapar"),
    ("我想喝水", "wǒ xiǎng hē shuǐ", "I want to drink water", "aku mau minum air"),
    ("很好吃", "hěn hǎochī", "it's very tasty", "enak sekali"),
    ("我喜欢你", "wǒ xǐhuan nǐ", "I like you", "aku suka kamu"),
    ("加油！", "jiāyóu", "you can do it!", "semangat, kamu bisa!"),
]

_PRACTICE = re.compile(r"\b(?:practi[cs]e|lessons?|teach|learn|phrases?|latihan|latih|belajar|ajar\w*|frasa)\b|练习|練習|教我|学习", re.I)
_CHINESE = re.compile(r"\b(?:chinese|mandarin|tionghoa|china|cina)\b|中文|普通话|汉语", re.I)
_FOOD = re.compile(r"\b(?:food|recipe|cook\w*|histor\w*|resep|masak\w*|sejarah)\b", re.I)


def mandarin_lesson(message: str, language: str, count: int = 5) -> str:
    """Phrases to teach, one per line, or "" when the message doesn't ask to practice Mandarin."""
    if not (_PRACTICE.search(message) and _CHINESE.search(message)) or _FOOD.search(message):
        return ""
    # Without a clear language, English. Chinese speakers get the English meaning too.
    column = 3 if language == "Indonesian" else 2
    return "\n".join(f"{p[0]} ({p[column]})" for p in random.sample(MANDARIN, count))
