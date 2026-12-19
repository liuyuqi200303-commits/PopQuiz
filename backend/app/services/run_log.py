"""每个练习服务独立保留近期运行。只记录步骤名称和程序生成的摘要。"""

from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from threading import Lock
from time import perf_counter
from typing import Iterator, Literal
from uuid import uuid4

from backend.app.domain.routing import RoutingDecision


# 统计使用稳定的业务标识，界面文案可以独立修改。
Role = Literal["generation", "verification", "author", "solver", "comparison", "judge", "reviewer"]
Outcome = Literal["fallback", "agree", "conflict", "uncertain", "resolved", "unresolved"]


@dataclass(eq=False)
class Step:
    name: str
    role: Role | None = None
    outcome: Outcome | None = None
    detail: str = ""
    started: float = field(default_factory=perf_counter)
    finished: float | None = None
    failed: bool = False

    def snapshot(self, now: float) -> dict:
        status = "running" if self.finished is None else "completed"
        return {
            "name": self.name,
            "role": self.role,
            "outcome": self.outcome,
            "detail": self.detail,
            "status": "failed" if self.failed else status,
            "duration_ms": round(((self.finished or now) - self.started) * 1000),
        }


@dataclass
class ModelCall:
    owner: Step
    tokens: tuple[int, int] | None = None

    def report(self, incoming: object, outgoing: object) -> None:
        # 未返回用量与实际为零不同。异常统计字段不能影响正常答题。
        if type(incoming) is int and type(outgoing) is int and incoming >= 0 and outgoing >= 0:
            self.tokens = incoming, outgoing


@dataclass
class Usage:
    calls: int = 0
    missing: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, tokens: tuple[int, int] | None) -> None:
        self.calls += 1
        if tokens is None:
            self.missing += 1
        else:
            self.input_tokens += tokens[0]
            self.output_tokens += tokens[1]


@dataclass
class Run:
    task: Step
    routes: list[dict[str, str]] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid4().hex)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    steps: list[Step] = field(default_factory=list)
    calls: list[ModelCall] = field(default_factory=list)

    def snapshot(self) -> dict:
        # 一次请求仅归属最内层步骤，任务汇总直接按请求计算，避免嵌套重复计数。
        calls = self.calls.copy()
        steps = self.steps.copy()
        total = Usage()
        by_step = {item: Usage() for item in steps}
        for call in calls:
            tokens = call.tokens
            total.add(tokens)
            if call.owner is not self.task:
                by_step[call.owner].add(tokens)
        now = perf_counter()
        return {
            "id": self.id,
            "created_at": self.created_at,
            **self.task.snapshot(now),
            "usage": asdict(total),
            "routes": self.routes.copy(),
            "steps": [
                {**item.snapshot(now), "usage": asdict(by_step[item])} for item in steps
            ],
        }


# LangGraph 将当前上下文传给节点。并发请求各自写入所属任务。
_current: ContextVar[Run | None] = ContextVar("popquiz_run", default=None)
_active_step: ContextVar[Step | None] = ContextVar("popquiz_step", default=None)


def record_route(decision: RoutingDecision) -> RoutingDecision:
    """在执行前记录选择，失败任务也能归因。禁止把计算出的答案写进日志。"""
    run = _current.get()
    if run is not None:
        run.routes.append({"route": decision.route, "reason": decision.reason})
    return decision


def start_model_call() -> ModelCall | None:
    run = _current.get()
    if run is None:
        return None
    call = ModelCall(_active_step.get() or run.task)
    run.calls.append(call)
    return call


@contextmanager
def _measure(item: Step) -> Iterator[Step]:
    try:
        yield item
    except Exception:
        item.failed = True
        raise
    finally:
        item.finished = perf_counter()


@contextmanager
def step(name: str, *, role: Role | None = None) -> Iterator[Step]:
    item = Step(name, role=role)
    run = _current.get()
    if run is not None:
        run.steps.append(item)
    token = _active_step.set(item)
    try:
        with _measure(item):
            yield item
    finally:
        _active_step.reset(token)


class RunLog:
    def __init__(self) -> None:
        self._runs: deque[Run] = deque(maxlen=100)
        self._lock = Lock()

    @contextmanager
    def task(self, name: str, *, role: Role | None = None) -> Iterator[Step]:
        run = Run(Step(name, role=role))
        with self._lock:
            self._runs.appendleft(run)
        token = _current.set(run)
        parent_step = _active_step.set(None)
        try:
            with _measure(run.task):
                yield run.task
        finally:
            _active_step.reset(parent_step)
            _current.reset(token)

    def recent(self) -> list[dict]:
        with self._lock:
            runs = list(self._runs)
        return [run.snapshot() for run in runs]
