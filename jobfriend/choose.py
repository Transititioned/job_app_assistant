"""Your computer's own file chooser. A browser won't let an extension pick the folder its chooser opens in; this one can.

Runs as its own short process, because a window needs the main thread: python -m jobfriend.choose file|folder <where to open>
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

from .store import UserError

_one = threading.Lock()


def nearest(path: str) -> str:
    """The folder asked for, or the closest one above it that's there."""
    p = Path(path) if path else Path.home()
    while not p.is_dir() and p.parent != p:
        p = p.parent
    return str(p if p.is_dir() else Path.home())


def choose(what: str, start: str) -> str:
    """The path chosen, or "" when the window was closed."""
    if not _one.acquire(blocking=False):
        raise UserError("A chooser is already open. Look for it behind your other windows.")
    try:
        r = subprocess.run([sys.executable, "-m", "jobfriend.choose", what, nearest(start)], capture_output=True, text=True, timeout=600, cwd=Path(__file__).resolve().parents[1])
        return json.loads(r.stdout)["path"]
    except subprocess.TimeoutExpired:
        raise UserError("The chooser was open for ten minutes, so it was closed. Try again.") from None
    except (OSError, ValueError, KeyError) as e:
        raise UserError("JobFriend couldn't open a file window on this computer.") from e
    finally:
        _one.release()


def main() -> None:
    import tkinter
    from tkinter import filedialog
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)    # sharp text on Windows
    except (ImportError, AttributeError, OSError):
        pass
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)                     # in front of the browser
    root.update()
    what, start = sys.argv[1:3]
    path = (filedialog.askdirectory(parent=root, initialdir=start, title="Choose a résumé folder", mustexist=True) if what == "folder" else
            filedialog.askopenfilename(parent=root, initialdir=start, title="Choose a résumé", filetypes=[("Word résumés", "*.docx")]))
    print(json.dumps({"path": str(path) if path else ""}))


if __name__ == "__main__":
    main()
