"""单机版百炼密钥按 Windows 用户和模型服务地址隔离。"""

from hashlib import sha256
from threading import Lock

from backend.app.domain.models import PracticeError
from backend.app.integrations.bailian import BailianReviewer
from backend.app.integrations.embeddings import BailianEmbedder
from backend.app.services.practice import PracticeService
from backend.app.services.scheduler import PracticeScheduler


class LocalModelKey:
    def __init__(self, base_url: str) -> None:
        self.target = "PopQuiz/DashScope/" + sha256(base_url.encode()).hexdigest()
        self._lock = Lock()

    def read(self) -> str | None:
        import win32cred
        import pywintypes

        try:
            record = win32cred.CredRead(self.target, win32cred.CRED_TYPE_GENERIC)
            return record["CredentialBlob"].decode("utf-16-le")
        except pywintypes.error as exc:
            if exc.winerror == 1168:  # ERROR_NOT_FOUND
                return None
            raise RuntimeError("无法读取 Windows 凭据管理器中的 PopQuiz 密钥。") from None

    def _write(self, key: str) -> None:
        import win32cred
        import pywintypes

        try:
            if key:
                win32cred.CredWrite({
                    "Type": win32cred.CRED_TYPE_GENERIC,
                    "TargetName": self.target,
                    "UserName": "PopQuiz",
                    "CredentialBlob": key,
                    "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
                }, 0)
            else:
                win32cred.CredDelete(self.target, win32cred.CRED_TYPE_GENERIC)
        except pywintypes.error as exc:
            if not key and exc.winerror == 1168:
                return
            raise PracticeError("无法更新 Windows 凭据管理器，请重试。") from None

    def update(self, key: str, *, practice: PracticeService, scheduler: PracticeScheduler) -> None:
        with self._lock:
            model = BailianReviewer(api_key=key)
            self._write(key)
            practice.set_model(model)
            practice.embedder = BailianEmbedder(key, model.base_url) if key else None
            scheduler.refresh_questions()
