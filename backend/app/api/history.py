"""学习历史查询与删除接口。"""

from typing import Annotated, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import AwareDatetime

from backend.app.db.history import HistoryStore
from backend.app.domain.history import HistoryPage
from backend.app.services.knowledge_profile import KnowledgeProfile, knowledge_profile


def history_routes(store: HistoryStore, verify_session: Callable) -> APIRouter:
    router = APIRouter(prefix="/v1/settings/history", dependencies=[Depends(verify_session)])

    @router.get("")
    def list_history(
        goal: Annotated[str, Query(max_length=160)] = "",
        from_at: AwareDatetime | None = None,
        before_at: AwareDatetime | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> HistoryPage:
        if from_at is not None and before_at is not None and from_at >= before_at:
            raise HTTPException(status_code=422, detail="开始日期必须早于结束日期。")
        return store.list(
            goal=goal.strip(), from_at=from_at, before_at=before_at, limit=limit, offset=offset,
        )

    @router.get("/profile")
    def profile(
        response: Response,
        goal: Annotated[str, Query(max_length=160)] = "",
        focus: Annotated[str, Query(max_length=80)] = "",
    ) -> KnowledgeProfile:
        response.headers["Cache-Control"] = "no-store"
        return knowledge_profile(store, goal.strip(), focus.strip())

    @router.delete("/{attempt_id}", status_code=204)
    def delete_attempt(attempt_id: str) -> Response:
        if not store.delete(attempt_id):
            raise HTTPException(status_code=404, detail="这条练习记录已不存在。")
        return Response(status_code=204)

    return router
