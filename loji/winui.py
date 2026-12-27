"""The Windows side of loji/apps.py: windows, UI Automation, keyboard and mouse.

Every call runs on its own thread with a time limit, because an app that hangs
(or shows a dialog while a button is being pressed) can block the caller.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes as wt
from dataclasses import replace
from functools import wraps
from pathlib import Path, PureWindowsPath

import psutil

from loji.apps import BLOCKED, App, AppError, Element, Window, _stem

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.EnumChildWindows.argtypes = [wt.HWND, WNDENUMPROC, wt.LPARAM]
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wt.HWND, wt.UINT], wt.HWND
user32.GetForegroundWindow.restype = wt.HWND
user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wt.POINT], wt.HWND
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t, wt.UINT, wt.UINT,
                                      ctypes.POINTER(ctypes.c_size_t)]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
for _f in ("IsWindow", "IsWindowVisible", "IsWindowEnabled", "IsIconic", "SetForegroundWindow", "BringWindowToTop"):
    getattr(user32, _f).argtypes = [wt.HWND]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
dwmapi.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]

# Tooltips and menus are windows of their own. They are read along with the app, never taken for the app itself.
POPUPS = {"#32768", "tooltips_class32", "Xaml_WindowedPopupClass", "Microsoft.UI.Content.PopupWindowSiteBridge"}
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT

KEYUP, UNICODE, EXTENDED = 2, 4, 1
VK = {"enter": 0x0D, "tab": 0x09, "escape": 0x1B, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
      "pageup": 0x21, "pagedown": 0x22, "home": 0x24, "end": 0x23, "ctrl": 0x11, "delete": 0x2E}
NAVIGATION = {"up", "down", "left", "right", "pageup", "pagedown", "home", "end", "delete"}

# UI Automation numbers (UIAutomationClient.h)
KINDS = {50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link", 50007: "listitem",
         50011: "menuitem", 50013: "radiobutton", 50015: "slider", 50019: "tab", 50020: "text", 50024: "treeitem",
         50029: "dataitem", 50030: "document", 50031: "button"}
P_TYPE, P_NAME, P_ID, P_PASSWORD, P_VALUE = 30003, 30005, 30011, 30019, 30045
P_ENABLED, P_OFFSCREEN = 30010, 30022
INVOKE, EXPAND, SELECT, TEXT, TOGGLE = 10000, 10005, 10010, 10014, 10015


def _start_com() -> None:
    """Load comtypes on a thread that never ends, so COM stays alive between calls."""
    ready, errors = threading.Event(), []

    def keep():
        try:
            sys.coinit_flags = 0  # multithreaded
            import comtypes.client
            comtypes.client.GetModule("UIAutomationCore.dll")
        except Exception as e:
            errors.append(e)
            ready.set()
            return
        ready.set()
        threading.Event().wait()
    threading.Thread(target=keep, daemon=True, name="com").start()
    ready.wait(60)
    if errors:
        raise AppError(f"Windows UI Automation isn't available: {errors[0]}")


def limited(seconds: float):
    def wrap(fn):
        @wraps(fn)
        def run(*args):
            out: dict = {}

            def work():
                try:
                    import comtypes
                    try:
                        comtypes.CoInitializeEx(0)
                    except OSError:
                        pass
                    out["value"] = fn(*args)
                except BaseException as e:
                    out["error"] = e
            t = threading.Thread(target=work, daemon=True)
            t.start()
            t.join(seconds)
            if t.is_alive():
                raise AppError(f"The app didn't answer within {seconds:.0f} seconds. It may be showing a dialog: "
                               "call look_at_app to check.")
            err = out.get("error")
            if isinstance(err, AppError):
                raise err
            if err is not None:
                raise AppError(f"Windows refused: {type(err).__name__}: {str(err)[:200]}") from err
            return out["value"]
        return run
    return wrap


def _pid(hwnd) -> int:
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _text(fn, hwnd) -> str:
    buf = ctypes.create_unicode_buffer(512)
    fn(hwnd, buf, 512)
    return buf.value


def _enum(fn, *args) -> list[int]:
    found: list[int] = []

    @WNDENUMPROC
    def cb(hwnd, _):
        found.append(hwnd)
        return True
    fn(*args, cb, 0)
    return found


@limited(5)
def _app_id(hwnd: int) -> str:
    from win32com.propsys import propsys, pscon
    store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
    return store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue() or ""


def _message(hwnd: int, msg: int, wparam: int = 0, lparam: int = 0) -> int:
    result = ctypes.c_size_t()
    if not user32.SendMessageTimeoutW(hwnd, msg, wparam, lparam, 2, 5000, ctypes.byref(result)):
        raise AppError("The app isn't responding, so the text may not be there. Call look_at_app to check.")
    return result.value


def package_of(exe: str) -> str:
    """C:\\Program Files\\WindowsApps\\Name_1.2_x64__publisher\\x.exe -> name_publisher"""
    parts = PureWindowsPath(exe).parts
    for i, p in enumerate(parts[:-1]):
        if p.lower() == "windowsapps":
            bits = parts[i + 1].split("_")
            return f"{bits[0]}_{bits[-1]}".lower() if len(bits) >= 3 else ""
    return ""


class WinUI:
    def __init__(self):
        try:  # real pixels, so mouse clicks land where UI Automation says
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass
        _start_com()
        self._start: dict[str, tuple[str, str]] = {}
        self._start_at = 0.0

    # -- which app is it -----------------------------------------------------------
    def _start_menu(self) -> dict[str, tuple[str, str]]:
        if time.monotonic() - self._start_at > 300 or not self._start:
            cmd = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                   "ConvertTo-Json -Compress @(Get-StartApps | Select-Object Name,AppID)")
            try:
                raw = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                                     capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                                     creationflags=subprocess.CREATE_NO_WINDOW).stdout
                items = json.loads(raw.decode("utf-8-sig", "replace") or "[]")
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                raise AppError(f"Could not read the Start menu: {e}") from e
            self._start = {i["Name"].strip().lower(): (i["Name"], i["AppID"]) for i in items if i.get("AppID")}
            self._start_at = time.monotonic()
        return self._start

    @staticmethod
    @limited(20)
    def _shortcut(name: str) -> tuple[str, str]:
        """(target, arguments) of the app's Start menu shortcut."""
        import comtypes.client
        shell = comtypes.client.CreateObject("WScript.Shell", dynamic=True)
        for base in (os.environ.get("ProgramData", ""), os.environ.get("APPDATA", "")):
            for lnk in Path(base, "Microsoft/Windows/Start Menu/Programs").rglob("*.lnk"):
                if lnk.stem.lower() == name.lower():
                    s = shell.CreateShortcut(str(lnk))
                    return s.TargetPath or "", s.Arguments or ""
        return "", ""

    def resolve(self, app: App) -> App:
        """Fill in what to start and which process it is, from the Start menu name."""
        if app.open and app.process:
            return app
        if app.open:
            raise AppError(f"apps.yaml: {app.name} needs a 'process' line (its .exe name in Task Manager).")
        entry = self._start_menu().get(app.name.lower())
        if not entry:
            raise AppError(f"{app.name} isn't in the Start menu under that name. Timothy can add an 'open' line "
                           "for it in apps.yaml.")
        name, app_id = entry
        process = app.process
        target = args = ""
        if "!" in app_id:                                    # Microsoft Store app
            process = process or (f"package:{app_id.split('!')[0].lower()}",)
        else:
            target, args = self._shortcut(name)
            if not process:
                words = args.replace("=", " ").split()       # Discord: Update.exe --processStart Discord.exe
                started = next((w for w in words if w.lower().endswith(".exe")), "") if _stem(target) == "update" else ""
                exe = started or (target if target.lower().endswith(".exe") else "") or (
                    app_id if app_id.lower().endswith(".exe") else f"{name}.exe")
                process = (PureWindowsPath(exe).name,)
        stems = {_stem(target), _stem(app_id), *(_stem(p) for p in process)}
        if stems & BLOCKED or "windowsterminal" in app_id.lower():
            raise AppError(f"{app.name} can run commands, so Loji is not allowed to open it.")
        return replace(app, open=f"shell:AppsFolder\\{app_id}", process=process)

    # -- windows ---------------------------------------------------------------------
    @staticmethod
    def _belongs(pid: int, app: App) -> bool:
        try:
            p = psutil.Process(pid)
            name = p.name()
            if _stem(name) in BLOCKED:
                return False
            for want in app.process:
                if want.startswith("package:"):
                    if package_of(p.exe()) == want[8:]:
                        return True
                elif _stem(name) == _stem(want):
                    return True
        except (psutil.Error, OSError):
            pass
        return False

    def _package_runs(self, hwnd: int, app: App) -> bool:
        """A minimised Store app leaves its frame, but the frame still carries the app's ID."""
        try:
            package = _app_id(hwnd).split("!")[0].lower()
        except AppError:
            return False
        if not package:
            return False
        for p in psutil.process_iter():
            try:
                if package_of(p.exe()) == package and self._belongs(p.pid, app):
                    return True
            except (psutil.Error, OSError):
                continue
        return False

    def windows(self, app: App) -> list[Window]:
        """Open windows of the app, front one first."""
        out = []
        for hwnd in _enum(user32.EnumWindows):
            title = _text(user32.GetWindowTextW, hwnd)
            if not title or not user32.IsWindowVisible(hwnd):
                continue
            if _text(user32.GetClassNameW, hwnd) in POPUPS:
                continue
            minimised = bool(user32.IsIconic(hwnd))
            cloaked = wt.DWORD()     # suspended, or on another virtual desktop
            dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
            if cloaked.value and not minimised:
                continue
            pids = {_pid(hwnd)}
            if _text(user32.GetClassNameW, hwnd) == "ApplicationFrameWindow":
                # Store apps are drawn inside a frame that belongs to another process
                pids = {_pid(h) for h in _enum(user32.EnumChildWindows, hwnd)} - pids
                if minimised and not pids and self._package_runs(hwnd, app):
                    out.append(Window(hwnd, title))
                    continue
            if any(self._belongs(p, app) for p in pids):
                out.append(Window(hwnd, title))
        return out

    def launch(self, app: App) -> None:
        try:
            if app.args:
                os.startfile(app.open, "open", app.args)
            else:
                os.startfile(app.open)
        except OSError as e:
            raise AppError(f"{app.name} could not be started: {e.strerror or e}") from e

    @staticmethod
    def _is_front(hwnd: int) -> bool:
        fg = user32.GetForegroundWindow()
        return bool(fg) and (fg == hwnd or user32.GetAncestor(fg, 3) == hwnd)

    def front(self, win: Window) -> bool:
        if user32.IsIconic(win.hwnd):
            user32.ShowWindow(win.hwnd, 9)
        for _ in range(5):
            if self._is_front(win.hwnd):
                return True
            # Windows only lets a program that just had input change the front window
            _send([INPUT(0, _U(mi=MOUSEINPUT()))], check=False)
            user32.SetForegroundWindow(win.hwnd)
            user32.BringWindowToTop(win.hwnd)
            time.sleep(0.15)
        return self._is_front(win.hwnd)

    def _need_front(self, win: Window) -> None:
        if not self.front(win):
            raise AppError("The app couldn't be brought to the front, so nothing was typed or clicked. "
                           "The PC may be locked, or the app runs as administrator.")

    # -- reading -----------------------------------------------------------------------
    @limited(20)
    def look(self, win: Window) -> list[Element]:
        import comtypes.client
        from comtypes.gen import UIAutomationClient as U
        if user32.IsIconic(win.hwnd):    # a minimised window has nothing to read
            self.front(win)
            time.sleep(0.7)
        uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        cache = uia.CreateCacheRequest()
        for p in (P_TYPE, P_NAME, P_ID, P_PASSWORD, P_VALUE):
            cache.AddProperty(p)
        cond = uia.CreateAndCondition(uia.CreatePropertyCondition(P_OFFSCREEN, False),
                                      uia.CreatePropertyCondition(P_ENABLED, True))
        roots = [win.hwnd]
        pid = _pid(win.hwnd)
        roots += [h for h in _enum(user32.EnumWindows)     # open menus
                  if _text(user32.GetClassNameW, h) in POPUPS and user32.IsWindowVisible(h) and _pid(h) == pid]
        out = []
        for hwnd in roots:
            found = uia.ElementFromHandle(hwnd).FindAllBuildCache(4, cond, cache)   # 4 = descendants
            for i in range(min(found.Length, 3000)):
                el = found.GetElement(i)
                kind = KINDS.get(el.CachedControlType)
                if not kind:
                    continue
                name = " ".join((el.CachedName or "").split())
                password = bool(el.CachedIsPassword)
                value = ""
                if not password and kind in ("edit", "document", "combobox", "slider"):
                    value = str(el.GetCachedPropertyValue(P_VALUE) or "") or (
                        self._document_text(el, U) if kind != "slider" else "")
                if kind == "text" and not name:
                    continue
                out.append(Element(name, kind, el.CachedAutomationId or "", value.strip(), password, el))
        return out

    @limited(10)
    def focused(self, win: Window) -> Element | None:
        """The control that would get a key press."""
        import comtypes.client
        from comtypes.gen import UIAutomationClient as U
        self._need_front(win)
        el = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation).GetFocusedElement()
        return Element(" ".join((el.CurrentName or "").split()), KINDS.get(el.CurrentControlType, "other"), ref=el)

    @staticmethod
    def _pattern(el, number: int, interface):
        p = el.GetCurrentPattern(number)
        return p.QueryInterface(interface) if p else None

    def _document_text(self, el, U, limit: int = 1000) -> str:
        try:
            p = self._pattern(el, TEXT, U.IUIAutomationTextPattern)
            return (p.DocumentRange.GetText(limit) or "") if p else ""
        except Exception:
            return ""

    @limited(20)
    def read(self, e: Element) -> str:
        """Everything in a text field right now."""
        return self._read(e)

    def _read(self, e: Element) -> str:
        from comtypes.gen import UIAutomationClient as U
        text = self._document_text(e.ref, U, -1) or str(e.ref.GetCurrentPropertyValue(P_VALUE) or "")
        return text.replace("\r\n", "\n").replace("\r", "\n")

    @staticmethod
    def _check_same(e: Element) -> None:
        import comtypes
        try:
            name = " ".join((e.ref.CurrentName or "").split())
        except comtypes.COMError as err:
            raise AppError("That control is gone. Call look_at_app again.") from err
        if name != e.name:
            raise AppError("The screen changed. Call look_at_app again.")

    # -- acting --------------------------------------------------------------------------
    @limited(15)
    def click(self, win: Window, e: Element) -> None:
        from comtypes.gen import UIAutomationClient as U
        self._check_same(e)
        self._need_front(win)
        if e.kind in ("edit", "document"):
            e.ref.SetFocus()
            return
        for number, interface, method in (
                (INVOKE, U.IUIAutomationInvokePattern, "Invoke"), (TOGGLE, U.IUIAutomationTogglePattern, "Toggle"),
                (SELECT, U.IUIAutomationSelectionItemPattern, "Select"),
                (EXPAND, U.IUIAutomationExpandCollapsePattern, "Expand")):
            p = self._pattern(e.ref, number, interface)
            if p:
                getattr(p, method)()
                return
        r = e.ref.CurrentBoundingRectangle
        pt = wt.POINT((r.left + r.right) // 2, (r.top + r.bottom) // 2)
        at = user32.WindowFromPoint(pt)
        if r.right <= r.left or not at or _pid(user32.GetAncestor(at, 2)) != _pid(win.hwnd):
            raise AppError("That control is covered or off screen.")
        user32.SetCursorPos(pt.x, pt.y)
        _send([INPUT(0, _U(mi=MOUSEINPUT(dwFlags=f))) for f in (2, 4)])

    @limited(240)
    def type(self, win: Window, e: Element | None, text: str, replace_all: bool, enter: bool) -> bool:
        """True if the text was read back and is right. Wrong text raises, before Enter is pressed."""
        if not user32.IsWindow(win.hwnd):
            raise AppError("That window is gone, so nothing was typed. Call open_app again.")
        if not user32.IsWindowEnabled(win.hwnd):
            raise AppError("The app is showing a dialog. Call look_at_app to see it.")
        field = 0
        if e:
            self._check_same(e)
            field = self._native_field(win, e)
        if field:
            self.front(win)     # only so he can see it: the text goes to this one field, wherever the keyboard is
            checked = self._insert(field, e, text, replace_all)
        else:
            self._need_front(win)
            checked = self._type_keys(win, e, text, replace_all)
        if enter and field:
            self._need_front(win)
            e.ref.SetFocus()
        if enter:
            time.sleep(0.15)
            if not self._is_front(win.hwnd):
                raise AppError("Another window came to the front, so Enter was not pressed.")
            _send(_key("enter"))
            time.sleep(0.15)
        return checked

    @staticmethod
    def _native_field(win: Window, e: Element) -> int:
        """The field's own window handle, for classic text boxes such as Notepad's page. 0 for all others."""
        hwnd = e.ref.CurrentNativeWindowHandle or 0
        if not hwnd or user32.GetAncestor(hwnd, 2) != win.hwnd:
            return 0
        name = _text(user32.GetClassNameW, hwnd).lower()
        return hwnd if name == "edit" or name.startswith("richedit") else 0

    def _insert(self, field: int, e: Element, text: str, replace_all: bool) -> bool:
        """Hand over the whole text at once, without the keyboard, so nothing can garble or misplace it."""
        before = "" if replace_all else self._read(e)
        end = _message(field, 0x0E)                                         # WM_GETTEXTLENGTH
        _message(field, 0xB1, *((0, -1) if replace_all else (end, end)))    # EM_SETSEL
        buf = ctypes.create_unicode_buffer(text.replace("\n", "\r\n"))
        _message(field, 0xC2, 1, ctypes.addressof(buf))                     # EM_REPLACESEL, can be undone
        checked, now = self._arrived(e, before + text)
        if not checked:
            raise AppError(f"The text didn't arrive correctly in the app. It now ends with: "
                           f"...{now[-len(text) - 20:]!r}. Tell Timothy it went wrong.")
        return True

    @staticmethod
    def _focus_content(win: Window) -> None:
        """A Store app that was just opened or restored can have the focus on its frame, which ignores typing."""
        import comtypes
        import comtypes.client
        from comtypes.gen import UIAutomationClient as U
        for h in _enum(user32.EnumChildWindows, win.hwnd):
            if _text(user32.GetClassNameW, h) == "Windows.UI.Core.CoreWindow":
                try:
                    uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
                    uia.ElementFromHandle(h).SetFocus()
                    time.sleep(0.1)
                except comtypes.COMError:
                    pass
                return

    def _arrived(self, e: Element, wanted: str) -> tuple[bool, str]:
        now = ""
        for _ in range(10):
            time.sleep(0.1)
            now = self._read(e)
            if now.rstrip("\n") == wanted.rstrip("\n"):
                return True, now
        return False, now

    def _type_keys(self, win: Window, e: Element | None, text: str, replace_all: bool) -> bool:
        before = "" if replace_all or not e else self._read(e)
        if not e:
            self._focus_content(win)
        for gap in (0.03, 0.08):     # a busy PC can garble keys: once more, slower
            if e:
                e.ref.SetFocus()
                time.sleep(0.1)
                if not e.ref.CurrentHasKeyboardFocus and e.kind == "edit":
                    raise AppError("That field doesn't accept typing right now.")
                if replace_all or gap > 0.03:
                    _send(_combo("ctrl", ord("A")) + _key("delete"))
                else:
                    _send(_combo("ctrl", VK["end"], EXTENDED))
                time.sleep(0.05)
            for i, c in enumerate(text):
                if not self._is_front(win.hwnd):
                    raise AppError(f"Another window came to the front, so typing stopped after {i} characters.")
                _send(_char(c))
                time.sleep(gap)
            if not e:
                return False
            checked, now = self._arrived(e, before + text)
            # Some fields can't be read. Only a text that did change and is wrong is an error.
            if checked or now == before or text.strip() in now:
                return checked
            if before.strip() or "\n" in text or e.kind != "edit":     # not hers to clear, or Enter may have sent it
                break
        raise AppError(f"The text came out wrong in the app. It now ends with: ...{now[-len(text) - 20:]!r}. "
                       "Tell Timothy it went wrong.")

    @limited(15)
    def new_tab(self, win: Window) -> bool:
        """Press the app's own "new tab" button. False if it has none (the classic Notepad)."""
        import comtypes.client
        from comtypes.gen import UIAutomationClient as U
        uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        el = uia.ElementFromHandle(win.hwnd).FindFirst(4, uia.CreatePropertyCondition(P_ID, "AddButton"))
        p = self._pattern(el, INVOKE, U.IUIAutomationInvokePattern) if el else None
        if not p:
            return False
        p.Invoke()
        return True

    @limited(10)
    def key(self, win: Window, key: str) -> None:
        self._need_front(win)
        if key.startswith("ctrl+"):
            _send(_combo("ctrl", ord(key[5:].upper())))
        else:
            _send(_key(key))

    def close(self, win: Window) -> bool:
        user32.PostMessageW(win.hwnd, 0x10, 0, 0)   # WM_CLOSE: the app may still ask about unsaved work
        for _ in range(20):
            time.sleep(0.2)
            if not user32.IsWindow(win.hwnd) or not user32.IsWindowVisible(win.hwnd):
                return True
        return False


def _ki(vk=0, scan=0, flags=0) -> INPUT:
    return INPUT(1, _U(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))


def _key(name: str) -> list[INPUT]:
    ext = EXTENDED if name in NAVIGATION else 0
    return [_ki(VK[name], flags=ext), _ki(VK[name], flags=ext | KEYUP)]


def _combo(modifier: str, vk: int, ext: int = 0) -> list[INPUT]:
    m = VK[modifier]
    return [_ki(m), _ki(vk, flags=ext), _ki(vk, flags=ext | KEYUP), _ki(m, flags=KEYUP)]


def _char(c: str) -> list[INPUT]:
    if c == "\n":
        return _key("enter")
    if c == "\t":
        return _key("tab")
    raw = c.encode("utf-16-le")
    units = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
    return [_ki(scan=u, flags=UNICODE | f) for u in units for f in (0, KEYUP)]


def _send(events: list[INPUT], check: bool = True) -> None:
    arr = (INPUT * len(events))(*events)
    if user32.SendInput(len(events), arr, ctypes.sizeof(INPUT)) != len(events) and check:
        raise AppError("Windows blocked the input. The PC may be locked, or the app runs as administrator.")
