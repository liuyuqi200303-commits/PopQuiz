"""本地设置页与提醒状态接口。"""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.db.history import HistoryStore
from backend.app.db.flashcards import FlashcardStore
from backend.app.db.notes import NoteStore
from backend.app.domain.audit import AuditResult
from backend.app.domain.code_bank import CODE_TOPICS
from backend.app.domain.models import MAX_GOAL_LENGTH
from backend.app.domain.settings import DEFAULT_DAILY_MINUTES, MAX_FOCUS_LENGTH, MAX_INTERVAL_MINUTES, PracticeSettings
from backend.app.domain.skills import SKILLS, normalize_skill_id
from backend.app.integrations.bailian import BailianReviewer, MissingKeyReviewer, ModelEnvironment
from backend.app.integrations.python_sandbox import DockerEnvironment, inspect_docker
from backend.app.services.practice import PracticeService
from backend.app.services.learning_plan import DailyPlan, daily_plan
from backend.app.services.favorites import FavoriteService
from backend.app.services.scheduler import PracticeScheduler, ScheduleStatus

from .favorites import favorites_routes
from .history import history_routes
from .flashcards import flashcard_routes
from .notes import notes_routes

SETTINGS_COOKIE = "popquiz_settings"


class SettingsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    goal: str = Field(max_length=MAX_GOAL_LENGTH)
    min_minutes: int = Field(ge=1, le=MAX_INTERVAL_MINUTES, strict=True)
    max_minutes: int = Field(ge=1, le=MAX_INTERVAL_MINUTES, strict=True)
    enabled: bool
    focus: str = Field(default="", max_length=MAX_FOCUS_LENGTH)
    hybrid_retrieval: bool = False
    exercise_type: str = "standard"
    code_topic: str = "random"
    daily_minutes: int = Field(default=DEFAULT_DAILY_MINUTES, ge=3, le=180, strict=True)

    @field_validator("code_topic")
    @classmethod
    def known_code_topic(cls, value: str) -> str:
        if value not in CODE_TOPICS:
            raise ValueError("请选择可用的代码专题。")
        return value

    @field_validator("exercise_type")
    @classmethod
    def known_skill(cls, value: str) -> str:
        value = normalize_skill_id(value)
        if value not in SKILLS:
            raise ValueError("请选择可用的练习类型。")
        return value

    @model_validator(mode="after")
    def validate_interval(self) -> "SettingsInput":
        if self.enabled and SKILLS[self.exercise_type].needs_direction and not self.goal:
            raise ValueError("开启提醒前，请填写学习目标。")
        if self.enabled and SKILLS[self.exercise_type].needs_direction and not self.focus:
            raise ValueError("开启提醒前，请选择或自定义一个学习方向。")
        if self.min_minutes > self.max_minutes:
            raise ValueError("最短间隔不能大于最长间隔。")
        return self


class DirectionRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    goal: str = Field(min_length=1, max_length=MAX_GOAL_LENGTH)


@dataclass(frozen=True)
class RuntimeEnvironment:
    model: ModelEnvironment
    docker: DockerEnvironment | None = None


def settings_routes(
    scheduler: PracticeScheduler, web_root: Path, request_exit: Callable[[], None],
    practice: PracticeService, history: HistoryStore | None,
    favorites: FavoriteService | None = None,
    notes: NoteStore | None = None,
    cards: FlashcardStore | None = None,
    *, account_scoped: bool = False,
    save_model_key: Callable[[str], None] | None = None,
) -> APIRouter:
    router = APIRouter()
    browser_token = token_urlsafe(32)

    def verify_session(request: Request) -> None:
        if account_scoped:
            return  # 共享服务已在分派到账号工作区前校验会话及来源。
        token = request.cookies.get(SETTINGS_COOKIE, "")
        origin = request.headers.get("origin")
        if not compare_digest(token.encode(), browser_token.encode()) or (
            origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}"
        ):
            raise HTTPException(status_code=403, detail="请重新打开本地设置页。")

    if history is not None:
        router.include_router(history_routes(history, verify_session))

        @router.get("/v1/settings/plan", dependencies=[Depends(verify_session)])
        def read_plan(response: Response) -> DailyPlan | None:
            response.headers["Cache-Control"] = "no-store"
            return daily_plan(history, scheduler.status().settings, date.today())

        if favorites is not None:
            router.include_router(favorites_routes(favorites, history, verify_session))
    if notes is not None:
        router.include_router(notes_routes(notes, verify_session, scheduler.refresh_questions))
    if cards is not None:
        router.include_router(flashcard_routes(cards, practice, scheduler, verify_session))

    @router.get("/", include_in_schema=False)
    def home() -> FileResponse:
        file = web_root / "index.html"
        if not file.is_file():
            raise HTTPException(status_code=503, detail="请先在 frontend 目录运行 npm run build。")
        return FileResponse(file, headers={"Cache-Control": "no-cache"})

    @router.get("/v1/settings")
    def read_settings(response: Response) -> ScheduleStatus:
        if not account_scoped:
            response.set_cookie(
                SETTINGS_COOKIE, browser_token, httponly=True, samesite="strict", path="/v1/settings",
            )
        response.headers["Cache-Control"] = "no-store"
        return scheduler.status()

    @router.put("/v1/settings")
    def save_settings(body: SettingsInput, request: Request) -> ScheduleStatus:
        verify_session(request)
        return scheduler.save(PracticeSettings(**body.model_dump()))

    if not account_scoped and save_model_key is not None:
        @router.put("/v1/settings/model-key", status_code=204, dependencies=[Depends(verify_session)])
        async def update_model_key(request: Request) -> Response:
            # 避免请求校验错误把原始密钥返回浏览器。
            try:
                body = await request.json()
            except ValueError:
                raise HTTPException(422, "密钥格式无效。") from None
            key = body.get("api_key") if isinstance(body, dict) else None
            if not isinstance(key, str) or len(key) > 512 or not all(33 <= ord(c) <= 126 for c in key):
                raise HTTPException(422, "密钥格式无效。")
            await run_in_threadpool(save_model_key, key)
            return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @router.get("/v1/settings/environment", dependencies=[Depends(verify_session)])
    def read_environment(response: Response, check_docker: bool = False) -> RuntimeEnvironment:
        response.headers["Cache-Control"] = "no-store"
        model = practice.model
        if isinstance(model, (BailianReviewer, MissingKeyReviewer)):
            model_environment = model.environment()
        else:
            model_environment = ModelEnvironment(model.describe(), "unknown")
        if (account_scoped or save_model_key is not None) and model_environment.status == "missing_key":
            model_environment = ModelEnvironment(model_environment.name, "missing_key", "请展开「个人模型密钥」进行配置。")
        return RuntimeEnvironment(model_environment, inspect_docker() if check_docker and not account_scoped else None)

    @router.get("/v1/settings/runs", dependencies=[Depends(verify_session)])
    def recent_runs(response: Response) -> list[dict]:
        response.headers["Cache-Control"] = "no-store"
        return practice.runs.recent()

    @router.post("/v1/settings/directions")
    def directions(body: DirectionRequest, request: Request) -> dict[str, tuple[str, ...]]:
        verify_session(request)
        return {"directions": practice.suggest_directions(body.goal)}

    @router.post("/v1/settings/question-audit")
    def question_audit(body: DirectionRequest, request: Request) -> AuditResult:
        verify_session(request)
        return practice.audit_question(body.goal)

    @router.post("/v1/settings/show-question", status_code=204)
    def show_question(request: Request) -> Response:
        verify_session(request)
        if not scheduler.request_answer_window():
            raise HTTPException(status_code=409, detail="现在没有打开的答题窗口。")
        return Response(status_code=204)

    @router.post("/v1/settings/exit", status_code=204)
    def exit_service(request: Request) -> Response:
        verify_session(request)
        if account_scoped:
            raise HTTPException(status_code=409, detail="请在对应电脑的桌面客户端退出程序。")
        scheduler.stop()
        request_exit()
        return Response(status_code=204)

    return router
