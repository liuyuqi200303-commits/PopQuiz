"""FastAPI 应用工厂。"""

import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import Callable

from fastapi import FastAPI
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.app.db.history import HistoryStore
from backend.app.db.flashcards import FlashcardStore
from backend.app.db.notes import NoteStore
from backend.app.services.favorites import FavoriteService
from backend.app.services.practice import ModelGateway, PracticeService
from backend.app.services.scheduler import PracticeScheduler
from backend.app.domain.models import PracticeError
from backend.app.integrations.bailian import build_reviewer

from .api.routes import create_router
from .api.settings import settings_routes


def create_app(
    model: ModelGateway | None = None, *,
    api_token: str | None = None,
    scheduler: PracticeScheduler | None = None,
    web_root: Path | None = None,
    request_exit: Callable[[], None] | None = None,
    history: HistoryStore | None = None,
    favorites: FavoriteService | None = None,
    notes: NoteStore | None = None,
    cards: FlashcardStore | None = None,
    account_scoped: bool = False,
    practice_service: PracticeService | None = None,
    save_model_key: Callable[[str], None] | None = None,
) -> FastAPI:
    if model is None:
        model = build_reviewer()
    if api_token is None:
        api_token = os.environ.get("POPQUIZ_API_TOKEN", "").strip()

    async def run_schedule() -> None:
        while True:
            scheduler.tick()
            await asyncio.sleep(0.25)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if scheduler is None:
            yield
            return
        task = asyncio.create_task(run_schedule())
        try:
            yield
        finally:
            scheduler.stop()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    app = FastAPI(title="PopQuiz API", lifespan=lifespan)
    practice = practice_service if practice_service is not None else PracticeService(model, notes=notes)
    app.include_router(create_router(practice, api_token))
    if scheduler is not None:
        if web_root is None or request_exit is None:
            raise ValueError("后台练习需要指定网页目录和退出回调。")
        if not account_scoped:
            app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
        app.include_router(settings_routes(
            scheduler, web_root, request_exit, practice, history, favorites, notes, cards, account_scoped=account_scoped,
            save_model_key=save_model_key,
        ))
        if (web_root / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=web_root / "assets"), name="web-assets")

    @app.exception_handler(PracticeError)
    async def handle_practice_error(_request, exc: PracticeError) -> JSONResponse:
        return JSONResponse(
            status_code=503 if exc.retryable else 502,
            content={"message": str(exc), "retryable": exc.retryable},
        )

    return app
