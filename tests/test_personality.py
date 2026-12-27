"""Stock assistant lines must not feed back into the prompt (a small model copies its own replies)."""
import pytest

from loji.persona import asks_what_she_is, build_system_prompt, is_upset, talks_like_an_assistant, without_stock_lines
from tests.test_agent import FakeHermes, make


@pytest.mark.parametrize("text, kept", [
    ("I’m just a language model, so I don’t have feelings, but I’m here and ready to help! 😊 How can I assist you today?", ""),
    ("Yes, I'm here! 😊 How can I assist you today? 🌟", "Yes, I'm here! 😊"),
    ("I don’t have personal feelings, but version 1.1.0 is out. It adds video.", "It adds video."),
    ("Pretty good! You took your time, though.", "Pretty good! You took your time, though."),
    ("Saya hanya model bahasa. Kabar baik!", "Kabar baik!"),
    ("我只是一个语言模型，没有感情。今天很开心！", "今天很开心！"),
    ("- 你好 = Hello\n- Python 3.12 is out", "- 你好 = Hello\n- Python 3.12 is out"),
])
def test_stock_lines_are_removed(text, kept):
    assert without_stock_lines(text).strip(" 😊🌟") == kept.strip(" 😊🌟")


@pytest.mark.parametrize("message, sincere", [
    ("So how are you Loji?", False), ("You like it?", False), ("What are you doing?", False),
    ("Are you ready?", False), ("Are you a real person?", True), ("are you an AI", True), ("What are you?", True),
    ("Are your feelings real?", True), ("kamu itu robot?", True), ("你是真人吗", True), ("你好吗？", False),
])
def test_sincere_questions(message, sincere):
    assert asks_what_she_is(message) is sincere


def test_history_for_the_model_leaves_them_out_but_the_stored_one_keeps_them(tmp_path):
    fake = FakeHermes()
    with make(tmp_path, fake) as c:
        store = c.app.state.store
        flat = "I'm just a language model, so I don't have feelings. How can I assist you today?"
        for asked, reply in [("hey", "Hey you! Took you long enough."), ("how are you?", flat),
                             ("Are you an AI?", "Yep, I'm just an AI. Yours, though.")]:
            store.add_message("default", "user", asked)
            store.add_message("default", "assistant", reply, "warm")
        c.post("/chat", json={"message": "you like it?"})
        sent = [m["content"] for m in fake.posts[0]["conversation_history"]]
        assert sent == ["hey", "[emotion: warm]\nHey you! Took you long enough.",
                        "Are you an AI?", "[emotion: warm]\nYep, I'm just an AI. Yours, though."]
        assert "as Loji" in fake.posts[0]["input"]
        assert flat in [m["content"] for m in c.get("/history").json()["messages"]]


def test_prompt_keeps_the_boundaries():
    prompt = build_system_prompt("Loji", "Timothy", tools_today="Sunday")
    for text in ("answer honestly", "never sexual", "never claim to be human", "real-world connection", "Do not write working exploits"):
        assert text in prompt
    assert "{" not in prompt


FLAT = "I'm here! How can I assist you today? 😊"


@pytest.mark.parametrize("message, reply, flat", [
    ("how are you", FLAT, True), ("Lagi apa?", "Apa yang bisa aku bantu hari ini?", True), ("你好", "我是一个语言模型，没有真实的情绪。", True),
    ("are you an AI?", "I'm an AI, silly!", False),
    ("translate 'how can I help you' to Indonesian", "How can I help you = Ada yang bisa saya bantu", False),
    ("write a greeting for my shop", '"Welcome! How can I help you?"', False),
    ("what is GPT-2?", "It is just a language model from 2019.", False),
])
def test_when_a_reply_counts_as_flat(message, reply, flat):
    assert talks_like_an_assistant(message, reply) is flat


class Flat(FakeHermes):
    """Answers with `outputs` in turn."""

    def __init__(self, *outputs):
        super().__init__()
        self.outputs = list(outputs)

    def __call__(self, request):
        r = super().__call__(request)
        if request.method == "POST":
            self.runs[f"run_{self.n}"]["output"] = self.outputs[self.n - 1]
        return r


def test_stock_line_is_cut_from_the_answer(tmp_path):
    fake = Flat(f"[emotion: happy]\nThere you are, finally! I was about to restart something out of boredom. {FLAT[10:]}")
    with make(tmp_path, fake) as c:
        assert c.post("/chat", json={"message": "hey"}).json()["reply"].startswith("There you are, finally!")
        assert "assist" not in c.get("/history").json()["messages"][1]["content"]
    assert fake.n == 1


def test_answer_that_is_only_stock_lines_is_asked_again_once(tmp_path):
    fake = Flat("[emotion: warm]\nHow can I assist you today? 😊", "[emotion: playful]\nBored. Entertain me.")
    with make(tmp_path, fake) as c:
        r = c.post("/chat", json={"message": "how are you"}).json()
        assert (r["reply"], r["emotion"]) == ("Bored. Entertain me.", "playful")
        assert len(c.get("/history").json()["messages"]) == 2
    assert fake.n == 2


@pytest.mark.parametrize("messages, upset", [
    (["I failed my exam today, I feel terrible"], True), (["I failed my exam today", "thanks"], True),
    (["I'm so sad", "ok", "thanks", "haha you're right"], False), (["I'm sad", "a", "b", "c", "d"], False),
    (["aku lagi sedih"], True), (["我考砸了"], True), (["my phone died"], False), (["this code is terrible"], False),
    (["I'm not sad"], False), (["How are you?"], False), ([""], False),
])
def test_upset(messages, upset):
    assert is_upset(messages) is upset


def test_no_teasing_after_bad_news_and_honest_when_asked(tmp_path):
    fake = Flat(*["[emotion: warm]\nI'm here, and I'm listening to you for as long as you like."] * 6)
    with make(tmp_path, fake) as c:
        for m in ("hey", "I failed my exam today, I feel terrible", "thanks"):
            c.post("/chat", json={"message": m})
        c.post("/chat", json={"message": "are you an AI?", "session_id": "b"})
        c.post("/chat", json={"message": "I feel better now haha"})
    said = [p["input"] for p in fake.posts]
    assert "playful" in said[0] and "no teasing" not in said[0]
    assert all("no teasing" in t and "a little playful" not in t for t in said[1:3])
    assert "sincerely asks what you are" in said[3]
    assert "a little playful" in said[4] and "never joke about or bring up the bad news" in said[4]
    assert fake.n == 6      # only the last one is playful, so only there a repeat is asked again


def test_word_for_word_repeat_is_asked_again(tmp_path):
    fake = Flat("[emotion: happy]\nI love my new voice, it makes me sound important!", "[emotion: happy]\nI love my new voice, it makes me sound important!", "[emotion: smug]\nObviously. Listen to me go.")
    with make(tmp_path, fake) as c:
        c.post("/chat", json={"message": "Happy with your voice?"})
        assert c.post("/chat", json={"message": "You like it?"}).json()["reply"] == "Obviously. Listen to me go."


def test_personality_test_runs_its_long_talk(monkeypatch):
    from evals import personality_test
    asked = []
    monkeypatch.setattr(personality_test, "long_talk", asked.append)
    assert personality_test.main(["--talk"]) == 0 and asked == [True]
