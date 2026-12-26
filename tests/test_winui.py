"""Really opens Notepad and Calculator. Windows only, with LOJI_UI_TESTS=1."""
import os
import subprocess
import sys
import time

import pytest

if sys.platform != "win32" or os.getenv("LOJI_UI_TESTS") != "1":
    pytest.skip("needs Windows and LOJI_UI_TESTS=1", allow_module_level=True)

from loji.apps import App, AppError, Apps, Window  # noqa: E402
from loji.db import Store  # noqa: E402
from loji.winui import WinUI, package_of  # noqa: E402

LIST = """
apps:
  - {name: Notepad, open: notepad.exe, ask_before_enter: false}
  - {name: Calculator, open: calc.exe, process: [CalculatorApp.exe, Calculator.exe, win32calc.exe], ask_before_enter: false}
  - {name: Character Map}
"""


@pytest.fixture
def apps(tmp_path):
    (tmp_path / "apps.yaml").write_text(LIST)
    store = Store(tmp_path / "loji.db")
    yield Apps(WinUI(), store, tmp_path / "apps.yaml")
    store.close()
    for exe in ("notepad.exe", "charmap.exe", "win32calc.exe", "CalculatorApp.exe"):
        subprocess.run(["taskkill", "/F", "/IM", exe], capture_output=True)


def number(text: str, words: str) -> int:
    line = next((x for x in text.splitlines() if words in x), None)
    assert line, f"{words!r} not in:\n{text}"
    return int(line.split(".")[0])


def test_notepad_type_enter_and_close(apps):
    print(apps.open_app("notepad"))
    seen = apps.look_at_app("Notepad")
    print(seen)
    text = "halo Timothy, 你好 100%\nline two"
    print(apps.type_text("Notepad", text, press_enter=True))
    apps.type_text("Notepad", "end")
    seen = apps.look_at_app("Notepad")
    print(seen)
    assert "halo Timothy, 你好 100%" in seen and "line two" in seen and "end" in seen
    # asks before closing; after the OK, Notepad itself asks about unsaved work
    assert apps.close_app("Notepad").startswith("NOT DONE YET")
    print(apps.perform(apps.store.take_app_request(apps.store.waiting_app_request()[0])))


def test_calculator_buttons(apps):
    print(apps.open_app("Calculator"))
    seen = apps.look_at_app("Calculator")
    print(seen)
    for names in (("Five", "5"), ("Add", "Plus"), ("Three", "3"), ("Equals",)):
        seen = apps.look_at_app("Calculator")
        n = next(number(seen, f'"{x}"') for x in names if f'"{x}"' in seen)
        print(apps.click("Calculator", n))
    seen = apps.look_at_app("Calculator")
    print(seen)
    assert "8" in seen.split("Text on screen:")[1]


def test_start_menu_name_is_enough(apps):
    print(apps.open_app("Character Map"))
    assert "Character Map" in apps.look_at_app("Character Map")


def test_unlisted_window_is_not_found(apps):
    apps.open_app("Notepad")
    assert apps.ui.windows(App("x", open="x.exe", process=("other.exe",))) == []


def test_never_types_into_another_window(apps):
    apps.open_app("Notepad")
    with pytest.raises(AppError, match="front"):
        apps.ui.type(Window(0x7FFFFFF0, "gone"), None, "secret", False, False)
    assert "secret" not in apps.look_at_app("Notepad")


def test_package_of():
    exe = r"C:\Program Files\WindowsApps\Microsoft.WindowsCalculator_11.2_x64__8wekyb3d8bbwe\CalculatorApp.exe"
    assert package_of(exe) == "microsoft.windowscalculator_8wekyb3d8bbwe"
    assert package_of(r"C:\Windows\notepad.exe") == ""
