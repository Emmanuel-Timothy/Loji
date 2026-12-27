"""Stock assistant lines must not feed back into the prompt (a small model copies its own replies)."""
import pytest

from loji.persona import asks_what_she_is, build_system_prompt, without_stock_lines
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
