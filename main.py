"""从项目虚拟环境启动 PopQuiz。"""

from pathlib import Path
import subprocess
import sys


def main() -> int:
    entry = Path(__file__).resolve()
    venv = entry.parent / ".venv"
    if not getattr(sys, "frozen", False) and sys.prefix == sys.base_prefix:
        if sys.platform == "win32":
            name = "pythonw.exe" if Path(sys.executable).stem.casefold() == "pythonw" else "python.exe"
            python = venv / "Scripts" / name
        else:
            python = venv / "bin" / "python"
        if python.is_file():
            return subprocess.call([str(python), str(entry), *sys.argv[1:]])

    if len(sys.argv) in (2, 3) and sys.argv[1] == "--connect":
        from desktop.shared_client import main as connect

        connect(sys.argv[2] if len(sys.argv) == 3 else "")
        return 0

    from desktop.web_launcher import main as launch_desktop

    launch_desktop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
