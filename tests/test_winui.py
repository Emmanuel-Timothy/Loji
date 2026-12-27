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
from loji.winui import WinUI, package_of, user32  # noqa: E402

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
    text = "halo Timothy, 你好 100%\nline two 😀"
    out = apps.type_text("Notepad", text, press_enter=True)
    assert "exactly as given" in out, out
    out = apps.type_text("Notepad", "iii end: " + "the quick brown fox " * 10)
    assert "exactly as given" in out and "new page" not in out, out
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


def test_calculator_typed_sum_and_minimised(apps):
    apps.open_app("Calculator")
    assert 'type_text "12+7="' in apps.look_at_app("Calculator")
    out = apps.type_text("Calculator", "12+7=", press_enter=True)
    print(out)
    assert "19" in out
    win = apps._window(apps._app("Calculator"))
    user32.ShowWindow(win.hwnd, 6)
    assert user32.IsIconic(win.hwnd)
    assert "already open" in apps.open_app("Calculator")
    user32.ShowWindow(win.hwnd, 6)
    assert "19" in apps.look_at_app("Calculator")


@pytest.mark.parametrize("mine", ["my own note", ""])
def test_existing_note_stays_untouched(apps, tmp_path, mine):
    note = tmp_path / "mine.txt"
    note.write_text(mine)
    subprocess.Popen(["notepad.exe", str(note)])
    time.sleep(3)
    out = apps.type_text("Notepad", "halo from Loji", replace=True)     # what the model really sends
    print(out)
    assert "new page" in out
    seen = apps.look_at_app("Notepad")
    assert "halo from Loji" in seen and "my own note" not in seen
    assert note.read_text() == mine


def test_notepad_right_after_start_ten_times(apps):
    """The case that garbled text on a busy PC: type the moment the window exists."""
    for i in range(10):
        apps.open_app("Notepad")
        out = apps.type_text("Notepad", f"beli susu dan roti {i}\n", press_enter=True)
        assert "exactly as given" in out, out
        subprocess.run(["taskkill", "/F", "/IM", "notepad.exe"], capture_output=True)
        time.sleep(0.5)


def test_long_text_into_notepad_behind_another_window(apps):
    apps.open_app("Notepad")
    apps.open_app("Calculator")          # Notepad is behind it
    assert "exactly as given" in apps.type_text("Notepad", "x" * 3000)


def test_start_menu_name_is_enough(apps):
    print(apps.open_app("Character Map"))
    assert "Character Map" in apps.look_at_app("Character Map")


def test_unlisted_window_is_not_found(apps):
    apps.open_app("Notepad")
    assert apps.ui.windows(App("x", open="x.exe", process=("other.exe",))) == []


def test_never_types_into_another_window(apps):
    apps.open_app("Notepad")
    gone = Window(0x7FFFFFF0, "gone")
    with pytest.raises(AppError, match="gone"):
        apps.ui.type(gone, None, "secret", False, False)
    with pytest.raises(AppError, match="front"):       # what every key press checks first
        apps.ui.key(gone, "enter")
    assert "secret" not in apps.look_at_app("Notepad")


def test_package_of():
    exe = r"C:\Program Files\WindowsApps\Microsoft.WindowsCalculator_11.2_x64__8wekyb3d8bbwe\CalculatorApp.exe"
    assert package_of(exe) == "microsoft.windowscalculator_8wekyb3d8bbwe"
    assert package_of(r"C:\Windows\notepad.exe") == ""
