"""从项目虚拟环境启动 PopQuiz。"""

from pathlib import Path
import os
import subprocess
import sys


def main() -> int:
    entry = Path(__file__).resolve()
    home = Path(sys.executable).parent if getattr(sys, "frozen", False) else entry.parent
    temp = home / ".data" / "temp"
    temp.mkdir(parents=True, exist_ok=True)
    for variable in ("TEMP", "TMP", "TMPDIR", "SQLITE_TMPDIR"):
        os.environ[variable] = str(temp)
    os.environ["TIKTOKEN_CACHE_DIR"] = str(home / ".data" / "tiktoken")
    venv = entry.parent / ".venv"
    if not getattr(sys, "frozen", False) and sys.prefix == sys.base_prefix:
        if sys.platform == "win32":
            name = "pythonw.exe" if Path(sys.executable).stem.casefold() == "pythonw" else "python.exe"
            python = venv / "Scripts" / name
        else:
            python = venv / "bin" / "python"
        if python.is_file():
            return subprocess.call([str(python), str(entry), *sys.argv[1:]])

    from desktop.windows_exit import register_installation

    register_installation()
    if len(sys.argv) in (2, 3) and sys.argv[1] == "--connect":
        from desktop.shared_client import main as connect

        connect(sys.argv[2] if len(sys.argv) == 3 else "")
        return 0

    from desktop.web_launcher import main as launch_desktop

    launch_desktop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
