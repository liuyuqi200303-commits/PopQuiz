"""随桌面应用启动和停止本地 FastAPI 服务。"""

import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from secrets import token_urlsafe
from typing import Callable, Iterator

import uvicorn

from backend.app.db.history import HistoryStore
from backend.app.db.flashcards import FlashcardStore
from backend.app.db.notes import NoteStore
from backend.app.main import create_app
from backend.app.services.favorites import FavoriteService
from backend.app.services.practice import ModelGateway, PracticeService
from backend.app.services.scheduler import PracticeScheduler
from backend.app.integrations.bailian import build_reviewer

from .api_client import PracticeApiClient


@contextmanager
def local_api(
    model: ModelGateway | None = None, *,
    port: int = 0,
    scheduler: PracticeScheduler | None = None,
    web_root: Path | None = None,
    request_exit: Callable[[], None] | None = None,
    history: HistoryStore | None = None,
    favorites: FavoriteService | None = None,
    notes: NoteStore | None = None,
    cards: FlashcardStore | None = None,
    practice_service: PracticeService | None = None,
    save_model_key: Callable[[str], None] | None = None,
) -> Iterator[PracticeApiClient]:
    if model is None:
        model = build_reviewer()
    token = token_urlsafe(32)
    app = create_app(
        model, api_token=token, scheduler=scheduler, web_root=web_root, request_exit=request_exit,
        history=history, favorites=favorites, notes=notes, cards=cards,
        practice_service=practice_service, save_model_key=save_model_key,
    )
    config = uvicorn.Config(
        app, log_config=None, access_log=False, proxy_headers=False, timeout_graceful_shutdown=1,
    )
    server = uvicorn.Server(config)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))
        port = listener.getsockname()[1]
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [listener]}, name="popquiz-api", daemon=True,
        )
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            if not server.started:
                raise RuntimeError("本地 FastAPI 服务启动失败。")

            # HTTP 调用覆盖百炼客户端的自动重试和退避时间。
            timeout = getattr(model, "timeout", 45) * max(1, getattr(model, "attempts", 2)) + 10
            yield PracticeApiClient(f"http://127.0.0.1:{port}", token, model.describe(), timeout)
        finally:
            server.should_exit = True
            thread.join(timeout=3)
