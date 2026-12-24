"""Exercise the built installer in a fresh folder on an uninstalled Windows account."""

from pathlib import Path
import socket
import subprocess
import time
from uuid import uuid4
import winreg

import httpx
import win32event

ROOT = Path(__file__).resolve().parents[1]
SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]


def check_uninstalled():
    key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\PopQuiz.Desktop_is1"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key):
            raise RuntimeError("Refusing to replace an existing PopQuiz installation")
    except FileNotFoundError:
        pass


def main():
    check_uninstalled()
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", 8765))
    folder = ROOT / "build" / ("卸载测试 " + uuid4().hex[:8])
    folder.mkdir()
    with httpx.Client(base_url="http://127.0.0.1:8765", trust_env=False, timeout=2) as client:
        subprocess.run([ROOT / "dist/PopQuiz-Setup.exe", *SILENT, "/MERGETASKS=!desktopicon", f"/DIR={folder}"],
                       timeout=120, check=True)
        exe = folder / "PopQuiz.exe"
        uninstall, = folder.glob("unins*.exe")
        # A different installation's exit event must not be signalled.
        other = win32event.CreateEvent(None, True, False, r"Local\PopQuiz.Exit.D:%5COTHER")
        process = subprocess.Popen([exe], cwd=folder)
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                assert process.poll() is None, "PopQuiz exited during startup"
                try:
                    client.get("/v1/settings").raise_for_status()
                    break
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    time.sleep(.25)
            else:
                raise RuntimeError("PopQuiz did not start")
            time.sleep(1)
            print("Running, uninstalling", folder, flush=True)
            subprocess.run([uninstall, *SILENT], timeout=60, check=True)
            assert process.wait(timeout=5) == 0
            assert win32event.WaitForSingleObject(other, 0) == win32event.WAIT_TIMEOUT
            assert not exe.exists() and not (folder / "_internal").exists()
            assert (folder / ".data/settings.sqlite3").is_file()
            check_uninstalled()
            print("PASS: normal exit, binaries removed, data retained, unrelated event untouched")
        finally:
            if process.poll() is None:
                client.post("/v1/settings/exit")


if __name__ == "__main__":
    main()
