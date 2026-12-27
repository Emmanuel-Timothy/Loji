"""App tools with a fake Windows, and the confirm step through the core."""
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from loji.apps import EXAMPLE_FILE, App, AppError, Apps, Element, Window, build_server, find_app, load_apps, parse_app
from loji.config import load_config
from loji.db import Store
from loji.hermes import HermesClient
from loji.llm import OllamaClient
from loji.server import create_app

LIST = """
apps:
  - name: Notepad
    aliases: [notes]
    open: notepad.exe
    ask_before_enter: false
  - name: Sums
    open: calc.exe
    ask_before_enter: false
  - name: Paper
    open: paper.exe
    ask_before_enter: false
  - name: Chat
    open: chat.exe
  - name: Chrome
    open: chrome.exe
  - name: Sneaky
    process: x.exe
  - PowerShell
"""


class FakeUI:
    def __init__(self):
        self.open, self.log, self.elements, self.focus = {}, [], [], None
        self.title, self.new_page, self.has_tabs = "Untitled", True, True

    def resolve(self, app):
        if app.name == "Sneaky":     # its Start menu entry really starts cmd
            return replace(app, open="shell:AppsFolder\\x", process=("cmd.exe",))
        if app.name == "PowerShell":
            return replace(app, process=("powershell.exe",))
        return app

    def windows(self, app):
        return [Window(self.open[app.name], self.title)] if app.name in self.open else []

    def launch(self, app):
        self.log.append(("launch", app.name))
        if app.name not in self.open:
            self.open[app.name] = len(self.open) + 1
        elif self.new_page:
            self._blank()

    def new_tab(self, win):
        self.log.append(("tab",))
        if self.has_tabs and self.new_page:
            self._blank()
        return self.has_tabs

    def _blank(self):
        self.elements, self.title = [Element("Text", "document")], "Untitled - Notepad"

    def front(self, win): return True
    def look(self, win): return list(self.elements)
    def focused(self, win): return self.focus
    def click(self, win, e): self.log.append(("click", e.name))
    def type(self, win, e, text, rep, enter):
        self.log.append(("type", e.name if e else None, text, rep, enter))
        if e:
            e.value = text if rep else e.value + text
        return True

    def read(self, e): return e.value

    def key(self, win, key):
        self.log.append(("key", key))

    def close(self, win):
        self.log.append(("close", win.hwnd))
        return True


@pytest.fixture
def t(tmp_path):
    f = tmp_path / "apps.yaml"
    f.write_text(LIST, encoding="utf-8")
    ui, store = FakeUI(), Store(tmp_path / "loji.db")
    ui.elements = [Element("Message", "edit"), Element("Send", "button"), Element("Bold", "button"),
                   Element("", "button"), Element("Password", "edit", password=True, value="hunter2"),
                   Element("hello there", "text")]
    a = Apps(ui, store, f, sleep=lambda s: None)
    yield a, ui, store
    store.close()


# -- the list --------------------------------------------------------------------
def test_example_list_is_valid(tmp_path):
    apps, problems = load_apps(tmp_path / "apps.yaml", EXAMPLE_FILE)
    assert [a.name for a in apps] == ["Notepad", "Calculator", "Paint"] and not problems
    assert (tmp_path / "apps.yaml").exists()
    assert find_app(apps, "Kalkulator").name == "Calculator" and find_app(apps, "notepad.exe").name == "Notepad"


@pytest.mark.parametrize("entry", [
    {"name": "x", "open": "cmd.exe"}, {"name": "x", "open": r"C:\Windows\System32\cmd.exe"},
    {"name": "x", "open": "PowerShell"}, {"name": "x", "open": "clean.bat"}, {"name": "x", "process": "wt.exe"},
    {"name": "x", "open": r"shell:AppsFolder\Microsoft.WindowsTerminal_8wekyb3d8bbwe!App"}])
def test_terminals_and_scripts_are_refused(entry):
    with pytest.raises(AppError, match="run commands"):
        parse_app(entry)


def test_browsers_and_editors_are_open_only():
    assert parse_app("Google Chrome").usable() is False
    assert parse_app({"name": "Google Chrome", "use": True}).usable() is True
    assert parse_app({"name": "Visual Studio Code", "use": True}).usable() is False
    assert App("Mine", process=("Code.exe",), use=True).usable() is False
    assert parse_app("Spotify").usable() is True


def test_bad_yaml_and_bad_entries(tmp_path):
    f = tmp_path / "a.yaml"
    f.write_text("apps:\n  - name: Spotify\n  - {use: true}\n  - {name: X, use: maybe}\n")
    apps, problems = load_apps(f)
    assert [a.name for a in apps] == ["Spotify"] and len(problems) == 2
    f.write_text("apps: [")
    with pytest.raises(AppError, match="mistake"):
        load_apps(f)


# -- opening -----------------------------------------------------------------------
def test_open(t):
    a, ui, _ = t
    assert "is open now" in a.open_app("notes")
    assert "already open" in a.open_app("Notepad")
    assert ui.log == [("launch", "Notepad")]
    for name in ("Spotify", "cmd", r"C:\Windows\notepad.exe\..\calc"):
        with pytest.raises(AppError, match="not on Timothy's app list"):
            a.open_app(name)
    for name in ("Sneaky", "PowerShell"):
        with pytest.raises(AppError, match="run commands"):
            a.open_app(name)
    a.open_app("Chrome")
    with pytest.raises(AppError, match="not use it"):
        a.look_at_app("Chrome")
    assert len(ui.log) == 2


# -- using -------------------------------------------------------------------------
def test_look_click_type(t):
    a, ui, _ = t
    a.open_app("Notepad")
    with pytest.raises(AppError, match="look_at_app first"):
        a.click("Notepad", 1)
    seen = a.look_at_app("Notepad")
    assert '1. edit "Message"' in seen and "hello there" in seen and "hunter2" not in seen
    assert "Send" not in a.look_at_app("Notepad", find="bold") and '3. button "Bold"' in a.look_at_app("Notepad", "bold")
    a.click("Notepad", 3)
    a.type_text("Notepad", "hi", 1, press_enter=True)      # an empty untitled page is used as it is
    assert ui.log[1:] == [("click", "Bold"), ("type", "Message", "hi", False, False)]     # no key press in Notepad
    with pytest.raises(AppError, match="password"):
        a.type_text("Notepad", "x", 5)
    with pytest.raises(AppError, match="not a text field"):
        a.type_text("Notepad", "x", 2)
    with pytest.raises(AppError, match="can only press"):
        a.press_key("Notepad", "win+r")
    with pytest.raises(AppError, match="no control number"):
        a.click("Notepad", 99)


def test_risky_steps_wait_for_ok(t):
    a, ui, store = t
    a.open_app("Chat")
    a.look_at_app("Chat")
    for act, words in [(lambda: a.click("Chat", 2), 'Click "Send"'), (lambda: a.click("Chat", 4), "without a name"),
                       (lambda: a.type_text("Chat", "love you", 1, press_enter=True), "love you"),
                       (lambda: a.type_text("Chat", "a\nb", 1), "a\nb"),
                       (lambda: a.press_key("Chat", "Enter"), "Press Enter"),
                       (lambda: a.close_app("Chat"), "Close Chat")]:
        assert act().startswith("NOT DONE YET")
        rid, req = store.waiting_app_request()
        assert words in req["summary"]
        with pytest.raises(AppError, match="hasn't answered"):   # nothing else happens meanwhile
            a.click("Chat", 3)
        store.take_app_request(rid)
    assert ui.log == [("launch", "Chat")]


def test_labels_that_ask():
    from loji.apps import RISKY
    for s in ["Send", "Don't save", "Don’t save", "Delete file", "Buy now", "Kirim", "Hapus pesan", "发送", "删除", "OK", "是",
              "Approve"]:
        assert RISKY.search(s), s
    for s in ["Five", "Equals", "Bold", "Play", "Search", "New tab", "Cari", "搜索", "Clear entry", "Sender info"]:
        assert not RISKY.search(s), s


def test_enter_on_a_selected_risky_button_asks(t):
    a, ui, store = t
    a.open_app("Notepad")
    ui.focus = Element("Don't save", "button")
    assert a.press_key("Notepad", "enter").startswith("NOT DONE YET")
    assert len(ui.log) == 1


def test_replacing_a_document_asks(t):
    a, ui, store = t
    ui.elements = [Element("Text", "document", value="my novel")]
    a.open_app("Paper")
    for args in ({}, {"replace": True}):      # without looking first
        assert a.type_text("Paper", "x", **args).startswith("NOT DONE YET")
        store.drop_unasked_app_requests()
    ui.log.clear()
    a.open_app("Notepad")
    assert a.type_text("Notepad", "x", add_to_existing=True).startswith("NOT DONE YET")
    assert "after the text" in store.waiting_app_request()[1]["summary"] and len(ui.log) == 1


def test_file_named_untitled_is_not_a_blank_page(t):
    a, ui, _ = t
    mine = ui.elements = [Element("Text", "document")]
    ui.title, ui.has_tabs = "untitled ideas.txt - Notepad", False     # classic Notepad: a second window
    a.open_app("Notepad")
    assert "new page" in a.type_text("Notepad", "halo") and mine[0].value == ""
    assert [x[0] for x in ui.log] == ["launch", "tab", "launch", "type"]


@pytest.mark.parametrize("text", ["my novel", ""])
@pytest.mark.parametrize("args", [{}, {"replace": True}])
def test_open_notes_are_never_typed_into(t, text, args):
    a, ui, store = t
    mine = ui.elements = [Element("Text", "document", value=text)]
    ui.title = "novel.txt - Notepad"
    a.open_app("Notepad")
    ui.new_page = False                        # e.g. a dialog came up instead
    with pytest.raises(AppError, match="nothing was typed"):
        a.type_text("Notepad", "x", **args)
    ui.new_page = True
    assert "new page" in a.type_text("Notepad", "halo", **args)
    a.type_text("Notepad", " again")           # her own text: goes on, no third page
    assert mine[0].value == text and ui.elements[0].value == "halo again"
    assert [x[0] for x in ui.log] == ["launch", "tab", "launch", "tab", "type", "type"]


def test_keys_that_change_text_ask_in_his_notes(t):
    a, ui, store = t
    ui.elements, ui.title = [Element("Text", "document", value="my novel")], "novel.txt - Notepad"
    a.open_app("Notepad")
    for key in ("enter", "ctrl+z", "ctrl+s", "tab"):
        assert a.press_key("Notepad", key).startswith("NOT DONE YET")
        store.drop_unasked_app_requests()
    a.type_text("Notepad", "hers")
    a.press_key("Notepad", "ctrl+z")
    assert ui.log[-1] == ("key", "ctrl+z")
    ui.elements[0].value = "changed by him"
    a.press_key("Notepad", "ctrl+n")
    assert ui.elements[0].value == "" and ("key", "ctrl+n") not in ui.log


def test_waits_for_a_page_while_notepad_starts(t):
    a, ui, _ = t
    page, ui.elements, waits = Element("Text", "document"), [], []
    a.sleep = lambda s: waits.append(s) or (len(waits) > 4 and setattr(ui, "elements", [page]))
    a.open_app("Notepad")
    a.type_text("Notepad", "halo")
    assert page.value == "halo"


def test_calculator_types_a_sum_and_sees_the_result(t):
    a, ui, _ = t
    ui.elements = [Element("Five", "button"), Element("Display is 19", "text")]
    a.open_app("Sums")
    assert "type_text" in a.look_at_app("Sums")
    assert "Display is 19" in a.type_text("Sums", "12+7=", press_enter=True)
    assert ui.log[-1] == ("type", None, "12+7=", False, False)       # Enter would add 7 again
    assert "Display is 19" in a.press_key("Sums", "escape")


def test_typing_that_does_not_arrive_is_tried_again(t):
    a, ui, _ = t
    ui.elements = [Element("Display is 0", "text")]
    a.open_app("Sums")
    assert "may not have arrived" in a.type_text("Sums", "12+7=")
    assert len(ui.log) == 3                 # launch and two tries
    def arrives(*args):
        FakeUI.type(ui, *args)
        ui.elements = [Element("Display is 19", "text")]
    ui.type = arrives
    assert "Display is 19" in a.type_text("Sums", "12+7=") and len(ui.log) == 4


def test_core_answers_a_close_itself(tmp_path, t):
    a, ui, _ = t
    def close():
        a.open_app("Chat")
        a.close_app("Chat")
        return "ok"
    hermes, client = core(tmp_path, t, [close])
    with client as c:
        rid = c.post("/chat", json={"message": "close Chat"}).json()["pending_action"]["run_id"]
        assert c.post("/chat/confirm", json={"run_id": rid, "approve": True}).json()["reply"] == "Closed Chat."
        assert len(hermes.inputs) == 1


def test_perform_only_if_nothing_changed(t):
    a, ui, store = t
    ui.elements = [Element("Send", "button"), Element("Send", "button", value="second")]
    a.open_app("Chat")
    a.look_at_app("Chat")
    a.click("Chat", 2)
    req = store.take_app_request(store.waiting_app_request()[0])
    assert store.waiting_app_request() is None
    ui.title = "Chat with somebody else"
    with pytest.raises(AppError, match="has changed"):
        a.perform(req)
    ui.title = "Untitled"
    kept, ui.elements = ui.elements, ui.elements[:1]
    with pytest.raises(AppError, match="has changed"):
        a.perform(req)
    ui.elements = kept
    assert a.perform(req) == 'Clicked "Send" in Chat.'
    a.path.write_text("apps: []")
    with pytest.raises(AppError, match="not on"):
        a.perform(req)
    assert ui.log.count(("click", "Send")) == 1


def test_mcp_server_lists_the_tools(t):
    import asyncio
    server = build_server(t[0])
    tools = asyncio.run(server.list_tools())
    names = {x.name for x in getattr(tools, "tools", tools)}
    assert names == {"list_apps", "open_app", "look_at_app", "click", "type_text", "press_key", "close_app"}


# -- through the core -----------------------------------------------------------------
class Hermes:
    """Each run calls `step` (what the tools would do) and answers."""
    def __init__(self, steps): self.steps, self.inputs = list(steps), []

    def __call__(self, request):
        import json
        if request.method == "POST":
            self.inputs.append(json.loads(request.content)["input"])
            out = self.steps.pop(0)()
            return httpx.Response(200, json={"run_id": "r", "out": out}) if self._set(out) else None
        return httpx.Response(200, json={"status": "completed", "output": self.out})

    def _set(self, out):
        self.out = out
        return True


def core(tmp_path, t, steps):
    a, ui, store = t
    hermes = Hermes(steps)
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", agent_enabled=True)
    llm = OllamaClient(cfg, transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    h = HermesClient("http://hermes", "k", transport=httpx.MockTransport(hermes), sleep=lambda s: None)
    return hermes, TestClient(create_app(cfg, llm, h, apps=a))


def send(a):
    a.open_app("Chat")
    a.look_at_app("Chat")
    a.type_text("Chat", "halo", 1, press_enter=True)
    return "[emotion: happy]\nI sent it!"      # models do claim this too early


def test_core_asks_then_does_it_and_continues(tmp_path, t):
    a, ui, store = t
    hermes, client = core(tmp_path, t, [lambda: send(a), lambda: "[emotion: proud]\nSent!"])
    with client as c:
        r = c.post("/chat", json={"message": "say halo in Chat"}).json()
        assert "halo" in r["pending_action"]["summary"] and "I sent it" not in r["reply"]
        assert c.post("/chat", json={"message": "x"}).status_code == 409
        rid = r["pending_action"]["run_id"]
        assert ui.log == [("launch", "Chat")]
        r = c.post("/chat/confirm", json={"run_id": rid, "approve": True}).json()
        assert r["reply"] == "Sent!" and ui.log[-1] == ("type", "Message", "halo", False, True)
        assert "approved the step" in hermes.inputs[1]
        assert c.post("/chat/confirm", json={"run_id": rid, "approve": True}).status_code == 404
        assert [m["content"] for m in c.get("/history").json()["messages"]] == ["say halo in Chat", "Sent!"]


def test_core_deny_and_switch_off(tmp_path, t):
    from loji.switches import write_tools_switch
    a, ui, store = t
    _, client = core(tmp_path, t, [lambda: send(a), lambda: send(a)])
    with client as c:
        rid = c.post("/chat", json={"message": "a"}).json()["pending_action"]["run_id"]
        assert "left it alone" in c.post("/chat/confirm", json={"run_id": rid, "approve": False}).json()["reply"]
        rid = c.post("/chat", json={"message": "a"}).json()["pending_action"]["run_id"]
        write_tools_switch(tmp_path / "loji.db", False)
        assert "switched off" in c.post("/chat/confirm", json={"run_id": rid, "approve": True}).json()["reply"]
        assert ui.log == [("launch", "Chat")] and store.waiting_app_request() is None


def test_core_catches_a_claim_without_doing(tmp_path, t):
    a, ui, _ = t
    def only_open():
        a.open_app("Notepad")
        return "[emotion: happy]\nOpened and written!"
    lie = lambda: "[emotion: happy]\nDone, I wrote it!"
    def really():
        a.open_app("Notepad")
        a.type_text("Notepad", "halo")
        return "[emotion: happy]\nWritten!"
    hermes, client = core(tmp_path, t, [lie, really, only_open, lie, lambda: "It is an editor."])
    with client as c:
        def ask(m): return c.post("/chat", json={"message": m}).json()["reply"]
        assert ask("open Notepad and write: halo") == "Written!" and ui.log[-1][2] == "halo"
        assert "called no loji_apps tool that does this" in hermes.inputs[1] and "in English" in hermes.inputs[1]
        assert ask("buka Notepad dan tulis: beli susu").startswith("Maaf")      # only opened, then nothing: say so
        assert ask("how do I use Notepad?") == "It is an editor."              # a question may be answered
        assert not hermes.steps


def test_no_second_run_when_no_app_was_asked_for(tmp_path, t):
    hermes, client = core(tmp_path, t, [lambda: "A poem"])
    with client as c:
        assert c.post("/chat", json={"message": "write me a poem"}).json()["reply"] == "A poem"


def test_reply_language():
    from loji.persona import reply_language
    for m, lang in [("open Notepad and write: halo from Loji", "English"), ("buka kalkulator", "Indonesian"),
                    ("buka Notepad dan tulis: beli susu dan roti", "Indonesian"), ("打开计算器", "Chinese"),
                    ("use Calculator to work out 12 + 7", "English"), ("weather in Jakarta?", "English")]:
        assert reply_language(m, "Timothy") == lang, m
    assert "Timothy's message" in reply_language("Spotify", "Timothy")


def test_a_file_without_words_keeps_the_language_of_the_conversation():
    from loji.persona import reply_language
    assert "have been speaking" in reply_language("  ", "Timothy")
