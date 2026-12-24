"""Shared fixtures."""
import pytest

_roots = []  # see root()


@pytest.fixture
def root():
    """A hidden Tk window; skips without a display."""
    tk = pytest.importorskip("tkinter")
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    # Tcl aborts the whole process if its interpreter is garbage-collected on
    # another thread, which the server tests' threads can trigger. Keep them all.
    _roots.append(r)
    r.withdraw()
    yield r
    r.destroy()
