"""Let the Windows uninstaller request a normal exit for this installation."""

from pathlib import Path
import sys


_handle: int | None = None


def register_installation() -> None:
    global _handle
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return

    import win32event

    # Keep in sync with scripts/PopQuiz.iss. Escape the separator in kernel names.
    folder = str(Path(sys.executable).parent).upper().replace("%", "%25").replace("\\", "%5C")
    name = "Local\\PopQuiz.Exit." + folder
    # A manual-reset event also reaches shared clients launched from this copy.
    event = win32event.CreateEvent(None, True, False, name)
    # The OS releases this handle only on process exit, after the tray and server stop.
    _handle = event.Detach()


def watch_uninstall(root, on_exit) -> None:
    if _handle is None:
        return

    import win32event

    def check() -> None:
        if win32event.WaitForSingleObject(_handle, 0) == win32event.WAIT_OBJECT_0:
            on_exit()
        else:
            root.after(200, check)

    root.after(0, check)
