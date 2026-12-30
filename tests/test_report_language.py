"""Every line the checks can write has an Indonesian and a Chinese version."""
import ast
import itertools
import re
from pathlib import Path

import pytest

from loji import checkup, report_language, safety
from loji.checkup import RISKY_PORTS, judge, render_checkup
from loji.report_language import LINES, PHRASES, translate
from loji.safety import EVENTS, check_text, render_reports
from tests.test_checkup import DAY, MYSQL, healthy, rule

VARIABLES = {"meaning": None}      # rule texts, collected on their own


def texts(node):
    """All strings an expression can give, with 7 for every value."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return texts(node.body) + texts(node.orelse)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return [a + b for a, b in itertools.product(texts(node.left), texts(node.right))]
    if isinstance(node, ast.JoinedStr):
        parts = [texts(v.value) if isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.IfExp) else
                 ["7"] if isinstance(v, ast.FormattedValue) else [v.value] for v in node.values]
        return ["".join(p) for p in itertools.product(*parts)]
    return ["7"]


def written_lines():
    out = set()
    for module in (safety, checkup):
        for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "add" and len(node.args) == 2:
                out |= set(texts(node.args[1]))
    out |= {t for _, t, _ in safety.MESSAGE_RULES + safety.SCRIPT_RULES} | {f"The log says {m}." for _, m in EVENTS.values()}
    out |= {f"{m}: 7." for m in ("Other devices on your network can also reach", "Also listening to your network",
                                 "Listening, but I found no firewall rule that lets others in")}
    return sorted(t for t in out if re.search("[a-z]{3}", t) and not t.startswith(("7: 7", "The log says 7")))


def test_no_line_is_left_in_english():
    lines = written_lines()
    assert len(lines) > 100
    english = {row[0] for row in LINES}
    for language in ("Indonesian", "Chinese"):
        assert [t for t in lines if translate(t, language) == t] == []
    assert len(english) == len(LINES)


def test_places_match():
    for en, *others in LINES + PHRASES:
        for other in others:
            assert sorted(set(re.findall(r"\{(\d)\}", other))) == [str(i) for i in range(en.count("{}"))], en


def test_ports_and_unknown_items_are_covered():
    source = Path(checkup.__file__).read_text(encoding="utf-8")
    same = {"Telnet", "Remote Desktop"}
    for item in (set(RISKY_PORTS.values()) - same) | set(re.findall(r'unknown\.append\("([^"]+)"\)', source)):
        assert re.search("[\u4e00-\u9fff]", translate(item, "Chinese")), item


def test_whole_reports():
    facts = healthy(ports__ports=[MYSQL, {**MYSQL, "port": 33060}], rules__lines=[rule("Port 3306", "3306"), rule("Port 33060", "33060")],
                    hosts__entries=[("203.0.113.9", "a.example"), ("203.0.113.9", "b.example")], windows__bitlocker=0)
    report = render_checkup(*judge(facts, DAY), "Indonesian")
    assert ('Perangkat lain di jaringanmu bisa mengakses database MySQL (port 3306 dan 33060). Kalau hanya PC ini yang memakainya, '
            'matikan aturan firewall "Port 3306" dan "Port 33060" di Windows Defender Firewall, Advanced settings, Inbound Rules.') in report
    assert "2 nama situs, misalnya a[.]example, ke 203[.]0[.]113[.]9" in report and "17 hari yang lalu" in report and "enkripsi drive" in report
    assert "端口 3306 和 33060" in render_checkup(*judge(facts, DAY), "Chinese")
    link = check_text("https://bca-verifikasi.top/masuk")
    assert "situsnya sebenarnya milik bca-verifikasi[.]top" in render_reports([link], "Indonesian")
    assert render_reports([link], "the language of Timothy's message above") == render_reports([link])


@pytest.mark.parametrize("line", ["Inside it, a.exe: It's a .exe: opening it runs or changes things on your PC.",
                                  "Link inside: It downloads a program (.exe)."])
def test_lines_inside_lines(line):
    assert "PC-mu" in translate(line, "Indonesian") or "mengunduh program (.exe)" in translate(line, "Indonesian")


def test_hostile_text_is_only_copied():
    assert translate("It has a hidden command. Decoded, it says: {0} {x} \\1", "Indonesian").endswith("{0} {x} \\1")
    assert report_language.translate("x" * 5000 + " and more", "Chinese").endswith("等")
