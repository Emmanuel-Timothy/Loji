"""PC checkup: judging made-up answers from Windows, and one real run on Windows."""
import datetime as dt
import re
import sys

import pytest

from loji import safety
from loji.checkup import DANGER, PROBES, SUSPICIOUS, asks_for_checkup, gather, judge, let_in, firewall_rules, render_checkup
from tests.test_safety import Model, client, no_hermes

DAY = dt.date(2026, 12, 27)


def item(name="App", command=r'"C:\Program Files\App\app.exe"', program=r"C:\Program Files\App\app.exe", **kw):
    return {"name": name, "command": command, "program": program, "where": "startup", "off": False, "exists": True,
            "signature": "Valid", "signer": "App Inc", **kw}


def healthy(**changes):
    facts = {
        "defender": {"on": True, "realtime": True, "mode": "Normal", "tamper": True, "signature_age": 0, "scan_age": 2, "full_scan_age": 4294967295},
        "antivirus": {"products": [{"name": "Windows Defender", "on": True}]},
        "firewall": {"profiles": [{"name": n, "on": True} for n in ("Domain", "Private", "Public")]},
        "windows": {"build": 26200, "version": "25H2", "uac": 1, "uac_prompt": 5, "rdp_off": 1, "smb1": None, "secure_boot": 1,
                    "restart": False, "bitlocker": 1},
        "updates": {"last": "2026-12-10", "waiting": []},
        "startup": {"items": [item()]},
        "ports": {"ports": [{"port": 445, "program": "System", "network": True}, {"port": 11434, "program": "ollama.exe", "network": False}]},
        "rules": {"lines": []},
        "hosts": {"entries": [("127.0.0.1", "localhost")]},
    }
    for path, value in changes.items():
        part, _, key = path.partition("__")
        if key:
            facts[part][key] = value
        else:
            facts[part] = value
    return facts


def rule(name, ports="", allow=True, program="", extra=""):
    return (f"v2.32|Action={'Allow' if allow else 'Block'}|Active=TRUE|Dir=In|Protocol=6|" + "".join(f"LPort={p}|" for p in ports.split(",") if p)
            + (f"App={program}|" if program else "") + f"{extra}Name={name}|")


MYSQL = {"port": 3306, "program": "mysqld.exe", "path": r"C:\MySQL\mysqld.exe", "network": True}


def test_firewall_rules():
    def who(*rules):
        return let_in(MYSQL, firewall_rules(rules))
    assert let_in(MYSQL, None) is None and who() == ""
    assert who(rule("r", "80,3000-4000")) == "r" and who(rule("r", "80")) == "" and who(rule("r", "RPC")) == ""
    assert who(rule("r", program=r"c:\mysql\MYSQLD.exe")) == "r" and who(rule("r", program=r"C:\x.exe")) == ""
    assert who(rule("r", "3306"), rule("no", "3306", allow=False)) == ""
    assert who(rule("r", "3306"), rule("no", "3306", allow=False, extra="RA4=10.0.0.5|")) == "r"
    assert who(rule("store app", extra="AppPkgId=S-1-15-2-1|")) == "" and who(rule("service", extra="Svc=ssh|")) == ""
    assert who(rule("everything")) == "everything"
    assert not warnings(healthy(ports__ports=[MYSQL]))       # the firewall blocks it


def test_small_things_are_not_warnings():
    facts = healthy(updates__drivers=["Brother - Ports - 2.0"])
    assert not warnings(facts) and any("No hurry: 1 driver" in f.text for f in judge(facts, DAY)[0])


def test_most_important_first():
    found = warnings(healthy(ports__ports=[MYSQL], rules__lines=[rule("Port 3306", "3306")], windows__uac_prompt=0, updates__waiting=["KB1"],
                             hosts__entries=[("203.0.113.9", "a.example")]))
    assert ["MySQL" in found[0].text, "admin rights" in found[1].text, "waiting" in found[2].text, "hosts" in found[3].text] == [True] * 4


def test_uninstalled_antivirus_does_not_count():
    facts = healthy(defender__realtime=False, antivirus={"products": [{"name": "McAfee", "on": True, "gone": True}]})
    assert "isn't watching" in warnings(facts)[0].text


def warnings(facts):
    return [f for f in judge(facts, DAY)[0] if f.level >= SUSPICIOUS]


def test_healthy_pc():
    found, unknown = judge(healthy(), DAY)
    assert not [f for f in found if f.level >= SUSPICIOUS] and not unknown
    assert "nothing urgent found. I only looked" in render_checkup(found, unknown)


@pytest.mark.parametrize("change,words,level", [
    ({"defender__realtime": False}, "isn't watching", DANGER),
    ({"defender__signature_age": 20}, "20 days old", SUSPICIOUS),
    ({"firewall__profiles": [{"name": "Public", "on": False}]}, "off for: Public", DANGER),
    ({"windows__build": 19045}, "Windows 10", SUSPICIOUS), ({"windows__uac": 0}, "User Account Control", DANGER),
    ({"windows__rdp_off": 0}, "Remote Desktop", SUSPICIOUS), ({"windows__restart": True}, "restart", SUSPICIOUS),
    ({"updates__last": "2026-09-01"}, "117 days ago", SUSPICIOUS), ({"updates__waiting": "One"}, "1 update is waiting: One", SUSPICIOUS),
    ({"startup__items": [item(command="powershell -w hidden -enc " + "QUJD" * 9)]}, "hidden or downloaded", DANGER),
    ({"startup__items": [item(signature="NotSigned", program=r"C:\Users\T\AppData\Local\Temp\a.exe")]}, "odd folder", DANGER),
    ({"startup__items": [item(command=r"wscript C:\a.vbs")]}, "runs a script", SUSPICIOUS),
    ({"ports__ports": [{"port": 11434, "program": "ollama.exe", "network": True}], "rules": None}, "couldn't tell", SUSPICIOUS),
    ({"ports__ports": [MYSQL, {**MYSQL, "port": 33060}], "rules__lines": [rule("Port 3306", "3306"), rule("Port 33060", "33060")]},
     '3306 and 33060). If only this PC uses it, turn off the firewall rules "Port 3306" and "Port 33060"', SUSPICIOUS),
    ({"hosts__entries": [("203.0.113.9", "www.klikbca.com")]}, "www[.]klikbca[.]com", DANGER),
    ({"hosts__entries": [("203.0.113.9", "a.example"), ("203.0.113.9", "b.example")]}, "2 site names, such as a[.]example", SUSPICIOUS),
])
def test_problems(change, words, level):
    found = warnings(healthy(**change))
    assert len(found) == 1 and words in found[0].text and found[0].level == level, found


def test_other_antivirus_and_switched_off_startup():
    facts = healthy(defender__realtime=False, antivirus={"products": [{"name": "Windows Defender", "on": False}, {"name": "ESET", "on": True}]},
                    startup__items=[item(off=True, command="mshta http://x")])
    assert not warnings(facts) and any("ESET" in f.text for f in judge(facts, DAY)[0])


def test_no_answer_is_never_good_news():
    found, unknown = judge(dict.fromkeys(healthy()), DAY)
    assert found == []
    assert {"antivirus", "firewall", "open ports", "startup programs", "waiting updates", "hosts file"} <= set(unknown)


def test_scripts_only_read():
    verbs = set(re.findall(r"\b([A-Z][a-z]+)-[A-Z]\w+", " ".join(s for _, s in PROBES.values())))
    assert verbs <= {"Get", "Test", "Where", "ForEach", "Select", "Sort", "Split", "New"}
    for _, script in PROBES.values():
        assert '"' not in script and not re.search(r"\.(?:Download|Install|Delete|Remove|Save)\w*\(", script)
        assert set(re.findall(r"New-Object -ComObject (\S+?)[\s)]", script)) <= {"Shell.Application", "Microsoft.Update.Session", "WScript.Shell"}


@pytest.mark.parametrize("text,asked", [
    ("check my pc", True), ("Check my PC's security please", True), ("is my pc safe?", True), ("run a security check", True),
    ("am I hacked?", True), ("is my firewall on?", True), ("which open ports are on my pc", True), ("scan my laptop for viruses", True),
    ("cek pc aku dong", True), ("pc ku aman gak?", True), ("cek keamanan laptopku", True), ("检查一下我的电脑", True), ("我的电脑安全吗", True),
    ("how do I check my pc for viruses?", False), ("what is a firewall?", False), ("check my pc's RAM", False), ("how much disk space is left on my pc", False),
    ("is this safe?", False), ("hi", False), ("open notepad on my pc", False), ("my pc is slow", False),
])
def test_asks_for_checkup(text, asked):
    assert asks_for_checkup(text) is asked


def test_chat(tmp_path, monkeypatch):
    monkeypatch.setattr("loji.server.run_checkup", lambda: judge(healthy(defender__realtime=False), DAY))
    model = Model("[emotion: happy]\nYour PC is safe. Turn Defender back on.")
    with client(tmp_path, model, no_hermes) as c:
        r = c.post("/chat", json={"message": "check my pc"}).json()
        assert r["reply"].startswith("Turn Defender back on.\n\n🔎 PC checkup: Needs your attention (1)") and r["emotion"] == "concerned"
        c.post("/chat", json={"message": "what should I fix first?", "use_tools": False})
        assert "in order of importance" in model.sent[-1]["messages"][-1]["content"]
        r = c.post("/chat", json={"message": "check my pc", "use_tools": False}).json()
        assert "switched off" in r["reply"] and "🔎" not in r["reply"]


def test_wrong_port_numbers_never_reach_him(tmp_path, monkeypatch):
    facts = healthy(ports__ports=[MYSQL, {**MYSQL, "port": 33060}], rules__lines=[rule("Port 3306", "3306"), rule("Port 33060", "33060")])
    monkeypatch.setattr("loji.server.run_checkup", lambda: judge(facts, DAY))
    model = Model("[emotion: happy]\nMySQL is open. Turn off port 339060.")
    with client(tmp_path, model, no_hermes) as c:
        assert c.post("/chat", json={"message": "check my pc"}).json()["reply"].startswith("🔎")      # half a comment is worse than none
        model.reply = "[emotion: happy]\nDisable the rules for ports 3306 and 33260."
        r = c.post("/chat", json={"message": "apa yang harus aku perbaiki dulu?", "use_tools": False}).json()["reply"]
        assert r.startswith("⚠️ Other devices") and "33060" in r and "33260" not in r
        assert "Write in Indonesian" in model.sent[-1]["messages"][-1]["content"]


def test_nothing_is_made_up_after_a_switched_off_check(tmp_path):
    model = Model("[emotion: happy]\nI'm just a program, but I'm doing great! And you?")
    with client(tmp_path, model, no_hermes) as c:
        c.post("/chat", json={"message": "check my pc", "use_tools": False})
        r = c.post("/chat", json={"message": "what should I fix first?", "use_tools": False}).json()["reply"]
        assert "the PC check did not run" in model.sent[-1]["messages"][-1]["content"]
        assert r == "I'm doing great! And you?"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_real_windows():
    facts = gather()
    for name, value in facts.items():
        print(name, value)
    print(render_checkup(*judge(facts)))
    for name in ("firewall", "rules", "windows", "startup", "ports", "hosts", "updates"):
        assert facts[name] is not None, name


@pytest.mark.parametrize("text", ["Cek keamanan PC-ku", "cek PC-ku", "cek pc ku", "Cek keamanan komputerku", "cek laptop-ku dong", "PC-ku aman gak?"])
def test_asked_in_indonesian(text, tmp_path, monkeypatch):
    monkeypatch.setattr("loji.server.run_checkup", lambda: judge(healthy(defender__realtime=False), DAY))
    with client(tmp_path, Model("[emotion: happy]\nHm."), no_hermes) as c:
        assert "🔎 Cek PC: Perlu kamu perhatikan" in c.post("/chat", json={"message": text}).json()["reply"]


@pytest.mark.parametrize("text,bad", [
    ("Matikan firewall port 3306 dan 33060 jika hanya PC ini yang pakai.", True), ("Turn off the firewall for port 3306.", True),
    ("matikan port 3306 dan 33060 di firewall", True), ("关闭防火墙的端口。", True),
    ('Matikan aturan firewall "Port 3306".', False), ("Turn off the firewall rule.", False), ('关闭防火墙规则 "Port 3306"。', False),
    ("Never turn off the firewall.", False),
    ('Turn the rules off in Windows Firewall under "Outbound Rules".', True), ('beri aku akses admin untuk matikan aturan firewall "Port 3306"', True),
    ("Open Inbound Rules and disable the rule.", False), ("The firewall is off, turn it on.", False), ("防火墙已关闭，请打开。", False)])
def test_the_firewall_stays_on(text, bad):
    assert safety.wrong_advice(text) is bad


def test_wrong_advice_is_replaced(tmp_path, monkeypatch):
    facts = healthy(ports__ports=[MYSQL], rules__lines=[rule("Port 3306", "3306")])
    monkeypatch.setattr("loji.server.run_checkup", lambda: judge(facts, DAY))
    for said in ("Matikan port 3307. Lainnya di bawah.", "Matikan firewall port 3306. Lainnya di bawah."):
        (tmp_path / str(len(said))).mkdir()
        model = Model("[emotion: happy]\n" + said)
        with client(tmp_path / str(len(said)), model) as c:
            ask = lambda m, tools=True: c.post("/chat", json={"message": m, "use_tools": tools}).json()["reply"]
            assert ask("cek PC-ku").startswith("🔎")
            assert ask("Yang mana dulu?", False).startswith("⚠️ Perangkat lain"), said
