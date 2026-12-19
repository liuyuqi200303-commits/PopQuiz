"""单机版百炼密钥按 Windows 用户和模型服务地址隔离。"""

from hashlib import sha256
from pathlib import Path
from threading import Lock

from backend.app.domain.models import PracticeError
from backend.app.integrations.bailian import BailianReviewer
from backend.app.integrations.embeddings import BailianEmbedder
from backend.app.services.practice import PracticeService
from backend.app.services.scheduler import PracticeScheduler


class LocalModelKey:
    def __init__(self, base_url: str, data: Path) -> None:
        self._entropy = sha256(base_url.encode()).digest()
        self._path = data / "keys" / (self._entropy.hex() + ".dpapi")
        self._lock = Lock()

    def read(self) -> str | None:
        import win32crypt
        import pywintypes

        try:
            blob = self._path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            _, key = win32crypt.CryptUnprotectData(blob, self._entropy, None, None, 1)
            return key.decode("utf-8")
        except (pywintypes.error, ValueError):
            # 移动到其他电脑后允许用户重新配置密钥。
            return None

    def _write(self, key: str) -> None:
        import win32crypt
        import pywintypes

        try:
            if not key:
                self._path.unlink(missing_ok=True)
                return
            self._path.parent.mkdir(parents=True, exist_ok=True)
            blob = win32crypt.CryptProtectData(key.encode(), "PopQuiz", self._entropy, None, None, 1)
            pending = self._path.with_suffix(".tmp")
            pending.write_bytes(blob)
            pending.replace(self._path)
        except (OSError, pywintypes.error):
            raise PracticeError("无法保存加密密钥，请检查应用目录写入权限。") from None

    def update(self, key: str, *, practice: PracticeService, scheduler: PracticeScheduler) -> None:
        with self._lock:
            model = BailianReviewer(api_key=key)
            self._write(key)
            practice.set_model(model)
            practice.embedder = BailianEmbedder(key, model.base_url) if key else None
            scheduler.refresh_questions()
