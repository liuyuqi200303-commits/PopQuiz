"""Python runs only in an ephemeral local Linux container."""

from dataclasses import dataclass
import json
import os
import subprocess
from threading import Event, Thread
from time import monotonic
from typing import Literal
from uuid import uuid4

IMAGE = "python:3.12-slim"
OUTPUT_LIMIT = 32_768
SOURCE_LIMIT = 32_768
_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DOCKER = ["docker", "--host", (
    "npipe:////./pipe/dockerDesktopLinuxEngine" if os.name == "nt" else "unix:///var/run/docker.sock"
)]
_CLEAR_PROXY = [
    f"--env={name}=" for name in (
        "HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "ALL_PROXY", "NO_PROXY",
        "http_proxy", "https_proxy", "ftp_proxy", "all_proxy", "no_proxy",
    )
]
_HARNESS = """
import contextlib
import json
import resource
import sys

resource.setrlimit(resource.RLIMIT_CPU, (2, 3))
request = json.load(sys.stdin)
namespace = {}
with contextlib.redirect_stdout(sys.stderr):
    exec(compile(request["source"], "<submission>", "exec"), namespace)
    result = namespace[request["function"]](*request["args"])
print(json.dumps(result, ensure_ascii=True, allow_nan=False))
"""


@dataclass(frozen=True)
class SandboxResult:
    status: str
    value: object = None
    detail: str = ""


DockerStatus = Literal["ready", "missing_cli", "engine_offline", "missing_image", "unknown"]


@dataclass(frozen=True)
class DockerEnvironment:
    status: DockerStatus
    detail: str = ""


def _docker_issue(status: DockerStatus) -> DockerEnvironment:
    detail = {
        "ready": "",
        "missing_cli": "找不到 Docker 命令。请确认已安装 Docker Desktop，并将 Docker 加入 PATH。",
        "engine_offline": "Docker Linux 引擎未连接。请启动 Docker Desktop，等引擎就绪后重试。",
        "missing_image": f"缺少判题镜像 {IMAGE}。请在终端运行 docker pull {IMAGE}。",
        "unknown": "无法确认 Docker 判题环境。请检查 Docker Desktop 后重试。",
    }
    return DockerEnvironment(status, detail[status])


def _docker_error(stderr: str) -> DockerStatus:
    message = stderr.strip().lower()
    if any(text in message for text in (
        "failed to connect to the docker api", "cannot connect to the docker daemon",
        "error during connect:", "is the docker daemon running", "docker engine is not running",
    )):
        return "engine_offline"
    if "no such image" in message or "unable to find image" in message:
        return "missing_image"
    return "unknown"


def inspect_docker() -> DockerEnvironment:
    """只检查判题镜像在同一个 Linux 引擎上是否可用。"""
    try:
        result = subprocess.run(
            [*_DOCKER, "image", "inspect", "--format", "{{.Id}}", IMAGE],
            capture_output=True, timeout=4, creationflags=_WINDOW_FLAGS, check=False,
        )
    except FileNotFoundError:
        return _docker_issue("missing_cli")
    except (OSError, subprocess.TimeoutExpired):
        return _docker_issue("unknown")
    status = _docker_error(result.stderr.decode("utf-8", errors="replace")) if result.returncode else "ready"
    return _docker_issue(status)


def _failure_result(returncode: int, stderr: str) -> SandboxResult:
    message = stderr.lstrip().lower()
    if returncode == 125 or message.startswith((
        "failed to connect to the docker api", "cannot connect to the docker daemon", "error during connect:",
    )):
        return SandboxResult("unavailable", detail=_docker_issue(_docker_error(stderr)).detail)
    if returncode == 124:
        return SandboxResult("timeout")
    if returncode in (137, 152):
        return SandboxResult("limit")
    return SandboxResult("runtime", detail=stderr[-1000:].strip())


class PythonSandbox:
    def run(self, function: str, source: str, args: tuple, cancel: Event) -> SandboxResult:
        if cancel.is_set():
            return SandboxResult("cancelled")
        if len(source.encode("utf-8")) > SOURCE_LIMIT:
            return SandboxResult("runtime", detail="代码超过 32 KiB。")
        name = f"popquiz-case-{uuid4().hex}"
        command = [*_DOCKER, "run", "--pull=never", "--rm", "--name", name, "-i",
                   "--network=none", "--ipc=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                   "--pids-limit=16", "--memory=128m", "--memory-swap=128m", "--cpus=0.5",
                   "--user=65534:65534", "--log-driver=none", *_CLEAR_PROXY,
                   IMAGE, "timeout", "--kill-after=1s", "8s", "python", "-I", "-B", "-c", _HARNESS]
        payload = json.dumps({"function": function, "source": source, "args": args}).encode()
        try:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, creationflags=_WINDOW_FLAGS)
        except OSError:
            return SandboxResult("unavailable", detail=_docker_issue("missing_cli").detail)

        exceeded = Event()
        stdout, stderr = bytearray(), bytearray()

        def drain(stream, buffer):
            with stream:
                while chunk := stream.read1(4096):
                    space = OUTPUT_LIMIT - len(buffer)
                    buffer.extend(chunk[:space])
                    if len(chunk) > space:
                        exceeded.set()
                        break

        def send():
            try:
                with process.stdin:
                    process.stdin.write(payload)
            except OSError:
                pass

        workers = (
            Thread(target=send, daemon=True),
            Thread(target=drain, args=(process.stdout, stdout), daemon=True),
            Thread(target=drain, args=(process.stderr, stderr), daemon=True),
        )
        for worker in workers:
            worker.start()
        deadline = monotonic() + 12
        while process.poll() is None and not exceeded.is_set() and monotonic() < deadline:
            if cancel.wait(0.04):
                break
        if process.poll() is None:
            process.kill()
            process.wait()
            try:
                subprocess.run([*_DOCKER, "rm", "-f", name], capture_output=True,
                               timeout=5, creationflags=_WINDOW_FLAGS, check=False)
            except (OSError, subprocess.TimeoutExpired):
                pass
            return SandboxResult("cancelled" if cancel.is_set() else "output" if exceeded.is_set() else "timeout")
        for worker in workers:
            worker.join(timeout=1)
        if cancel.is_set():
            return SandboxResult("cancelled")
        if exceeded.is_set():
            return SandboxResult("output")
        if process.returncode:
            return _failure_result(process.returncode, stderr.decode("utf-8", errors="replace"))
        try:
            return SandboxResult("returned", json.loads(stdout))
        except (UnicodeError, ValueError):
            return SandboxResult("runtime", detail="函数没有返回可判定的 JSON 值。")
