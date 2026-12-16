"""共享站点。每个账号拥有独立的练习工作区，桌面端按账号领取提醒。"""

from dataclasses import asdict
import os
from pathlib import Path
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from typing import Callable
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .db.accounts import Account, Accounts, SESSION_SECONDS
from .db.favorites import FavoriteStore
from .db.flashcards import FlashcardStore
from .db.history import HistoryStore
from .db.notes import NoteStore
from .db.settings import SettingsStore
from .domain.history import PracticeAttempt
from .domain.models import ReviewResult
from .integrations.bailian import BailianReviewer
from .integrations.embeddings import BailianEmbedder
from .main import create_app
from .services.favorites import FavoriteService
from .services.practice import ModelGateway, PracticeService
from .services.scheduler import PracticeScheduler

COOKIE = "popquiz_account"
DEVICE_TIMEOUT = 30


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(pattern=r"^[a-zA-Z0-9_]{3,32}$")
    password: str = Field(min_length=8, max_length=128)


class ModelKey(BaseModel):
    api_key: str = Field(max_length=512)


class FinishReminder(BaseModel):
    id: str = Field(max_length=32)


class AttemptReview(BaseModel):
    result: ReviewResult | None = None


class AccountWorkspace:
    def __init__(self, folder: Path, model: ModelGateway, web_root: Path) -> None:
        self.history = HistoryStore(folder / "history.sqlite3")
        notes = NoteStore(folder / "notes.sqlite3")
        cards = FlashcardStore(folder / "flashcards.sqlite3")
        favorites = FavoriteService(FavoriteStore(folder / "favorites.sqlite3"), folder / "favorite-checkpoints.sqlite3")
        self.practice = PracticeService(model, self.history, notes, cards=cards)
        self.scheduler = PracticeScheduler(
            SettingsStore(folder / "settings.sqlite3"), self.practice.generate_for_settings, history=self.history,
        )
        self.api_token = token_urlsafe(32)
        self.app = create_app(
            model, api_token=self.api_token, scheduler=self.scheduler, web_root=web_root, request_exit=lambda: None,
            history=self.history, notes=notes, cards=cards, favorites=favorites, account_scoped=True,
            practice_service=self.practice,
        )
        self._device_lock = Lock()
        self._device_token = ""
        self._last_poll = 0.0
        self._reminder: dict | None = None

        @self.app.get("/v1/settings/device-status")
        def device_status() -> dict:
            with self._device_lock:
                connected = bool(self._device_token) and monotonic() - self._last_poll < DEVICE_TIMEOUT
                if not connected and self._device_token:
                    self._finish()
                    self._device_token = ""
                return {"connected": connected}

        @self.app.post("/v1/device/poll")
        def poll(request: Request) -> dict:
            with self._device_lock:
                now = monotonic()
                device = request.state.device_token
                if self._device_token and self._device_token != device:
                    if now - self._last_poll < DEVICE_TIMEOUT:
                        raise HTTPException(409, "这个账号已有一台正在接收提醒的电脑。")
                    self._finish()
                self._device_token, self._last_poll = device, now
                self.scheduler.tick()
                if self._reminder is None and (due := self.scheduler.take_due()) is not None:
                    exercise = self.practice.code_exercise(due.question.code_id) if due.question.code_id else None
                    self._reminder = {"id": uuid4().hex, "due": asdict(due), "code": asdict(exercise) if exercise else None}
                return {"reminder": self._reminder, "reveal": self.scheduler.take_window_request()}

        @self.app.post("/v1/device/finish")
        def finish(body: FinishReminder, request: Request) -> dict:
            with self._device_lock:
                if self._device_token == request.state.device_token and self._reminder and self._reminder["id"] == body.id:
                    self._finish()
                return {"ok": True}

        @self.app.post("/v1/device/attempts")
        def record(body: PracticeAttempt) -> dict:
            if len(body.answer) > 65_536:
                raise HTTPException(422, "作答内容太长。")
            self.history.add(body)
            return {"ok": True}

        @self.app.post("/v1/device/attempts/{attempt_id}/review")
        def complete(attempt_id: str, body: AttemptReview) -> dict:
            self.history.complete_review(attempt_id, body.result)
            return {"ok": True}

        @self.app.post("/v1/device/attempts/{attempt_id}/code-feedback")
        def code_feedback(attempt_id: str, body: ReviewResult) -> dict:
            self.history.save_code_feedback(attempt_id, body)
            return {"ok": True}

    def _finish(self) -> None:
        if self._reminder is not None:
            self._reminder = None
            self.scheduler.finish_question()

    def close_device(self, token: str) -> None:
        with self._device_lock:
            if self._device_token == token:
                self._finish()
                self._device_token = ""


def create_shared_app(
    data: Path | None = None, web_root: Path | None = None,
    model_factory: Callable[[], ModelGateway] | None = None,
) -> FastAPI:
    root = Path(__file__).resolve().parents[2]
    data = data or Path(os.environ.get("POPQUIZ_SHARED_DATA", str(root / ".data" / "shared")))
    web_root = web_root or root / "frontend" / "dist"
    accounts = Accounts(data / "accounts.sqlite3")
    profiles: dict[str, AccountWorkspace] = {}
    profiles_lock = Lock()

    def profile(account: Account) -> AccountWorkspace:
        with profiles_lock:
            if account.id not in profiles:
                # 用户在自己的网页会话中提供模型密钥。共享部署不用宿主机的密钥代付。
                model = model_factory() if model_factory else BailianReviewer(api_key="")
                profiles[account.id] = AccountWorkspace(data / "profiles" / account.id, model, web_root)
            return profiles[account.id]

    app = FastAPI(title="PopQuiz 共享站点")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": "请检查填写内容。用户名需为 3–32 个字母、数字或下划线，密码需为 8–128 个字符。"},
                            status_code=422)

    def verify_origin(request: Request) -> None:
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
            raise HTTPException(403, "请从 PopQuiz 设置网页发起请求。")

    def verify_browser_account(request: Request, account: Account) -> None:
        expected = request.headers.get("x-popquiz-account")
        if expected is not None and expected != account.username:
            raise HTTPException(409, "当前浏览器已切换账号，请重新打开设置。", headers={"X-PopQuiz-Session": "changed"})

    @app.middleware("http")
    async def private_routes(request: Request, call_next):
        path = request.url.path
        browser = path == "/v1/settings" or path.startswith("/v1/settings/")
        device = path.startswith("/v1/device/") or path in {"/v1/reviews", "/v1/code/review"}
        if not (browser or device) or path == "/v1/device/login":
            return await call_next(request)
        try:
            verify_origin(request)
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        token = request.cookies.get(COOKIE, "") if browser else request.headers.get("authorization", "").removeprefix("Bearer ")
        account = await run_in_threadpool(accounts.session_account, token)
        if account is None:
            return JSONResponse({"detail": "请先登录 PopQuiz。"}, status_code=401)
        if browser:
            try:
                verify_browser_account(request, account)
            except HTTPException as exc:
                return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
        workspace = await run_in_threadpool(profile, account)
        if path == "/v1/device/logout":
            await run_in_threadpool(workspace.close_device, token)
            await run_in_threadpool(accounts.end_session, token)
            return JSONResponse({"ok": True})
        scope = dict(request.scope)
        if device:
            scope["state"] = {"device_token": token}
            scope["headers"] = [(key, value) for key, value in scope["headers"] if key != b"authorization"] + [
                (b"authorization", f"Bearer {workspace.api_token}".encode()),
            ]
        return WorkspaceResponse(workspace.app, scope)

    def credentials_account(body: Credentials) -> Account:
        account = accounts.authenticate(body.username, body.password)
        if account is None:
            raise HTTPException(401, "用户名或密码不正确。")
        return account

    def sign_in(request: Request, response: Response, account: Account) -> dict:
        accounts.end_session(request.cookies.get(COOKIE, ""))
        response.set_cookie(COOKIE, accounts.start_session(account), max_age=SESSION_SECONDS,
                            httponly=True, samesite="strict", secure=request.url.scheme == "https")
        response.headers["Cache-Control"] = "no-store"
        return {"username": account.username}

    @app.post("/v1/auth/register", status_code=201)
    def register(body: Credentials, request: Request, response: Response) -> dict:
        verify_origin(request)
        account = accounts.register(body.username, body.password)
        if account is None:
            raise HTTPException(409, "这个用户名已被使用。")
        return sign_in(request, response, account)

    @app.post("/v1/auth/login")
    def login(body: Credentials, request: Request, response: Response) -> dict:
        verify_origin(request)
        return sign_in(request, response, credentials_account(body))

    @app.get("/v1/auth/session")
    def session(request: Request, response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        account = accounts.session_account(request.cookies.get(COOKIE, ""))
        return {"username": account.username if account else None}

    @app.post("/v1/auth/logout", status_code=204)
    def logout(request: Request) -> Response:
        verify_origin(request)
        token = request.cookies.get(COOKIE, "")
        account = accounts.session_account(token)
        if account is not None:
            verify_browser_account(request, account)
        accounts.end_session(token)
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, httponly=True, samesite="strict", secure=request.url.scheme == "https")
        return response

    @app.put("/v1/auth/model-key", status_code=204)
    def model_key(body: ModelKey, request: Request) -> Response:
        verify_origin(request)
        account = accounts.session_account(request.cookies.get(COOKIE, ""))
        if account is None:
            raise HTTPException(401, "请先登录 PopQuiz。")
        verify_browser_account(request, account)
        workspace = profile(account)
        model = BailianReviewer(api_key=body.api_key.strip())
        workspace.practice.set_model(model)
        workspace.practice.embedder = BailianEmbedder(model.api_key, model.base_url) if model.api_key else None
        workspace.scheduler.refresh_questions()
        return Response(status_code=204)

    @app.post("/v1/device/login")
    def device_login(body: Credentials, request: Request, response: Response) -> dict:
        verify_origin(request)
        account = credentials_account(body)
        response.headers["Cache-Control"] = "no-store"
        return {"username": account.username, "token": accounts.start_session(account)}

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/")
    def home() -> FileResponse:
        if not (web_root / "index.html").is_file():
            raise HTTPException(503, "请先构建 PopQuiz 网页。")
        return FileResponse(web_root / "index.html", headers={"Cache-Control": "no-cache"})

    if (web_root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=web_root / "assets"), name="assets")
    return app


class WorkspaceResponse(Response):
    """将当前 HTTP 请求交给已验证账号的内部路由。"""
    def __init__(self, app: FastAPI, scope: dict) -> None:
        super().__init__()
        self.app, self.scope = app, scope

    async def __call__(self, _scope, receive, send) -> None:
        await self.app(self.scope, receive, send)
