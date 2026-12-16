"""本地收藏夹与确认接口。"""

from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Response

from backend.app.db.history import HistoryStore
from backend.app.domain.favorites import DEFAULT_FOLDER_NAME, FavoriteCollection, FavoriteQuestion
from backend.app.services.favorites import FavoriteService, PendingFavorite
from backend.app.workflows.favorites import FavoriteDecision


def favorites_routes(
    favorites: FavoriteService, history: HistoryStore, verify_session: Callable,
) -> APIRouter:
    router = APIRouter(prefix="/v1/settings/favorites", dependencies=[Depends(verify_session)])

    @router.get("")
    def list_favorites() -> FavoriteCollection:
        return FavoriteCollection(DEFAULT_FOLDER_NAME, favorites.store.list())

    @router.post("/questions/{attempt_id}")
    def begin_favorite(attempt_id: str) -> PendingFavorite:
        attempt = history.get(attempt_id)
        if attempt is None:
            raise HTTPException(status_code=404, detail="这条练习记录已不存在。")
        return favorites.begin(FavoriteQuestion.from_attempt(attempt))

    @router.post("/requests/{request_id}")
    def finish_favorite(request_id: str, decision: FavoriteDecision) -> dict[str, bool]:
        try:
            return {"saved": favorites.finish(request_id, decision.approved)}
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="这条收藏申请已不存在。") from exc

    @router.delete("/questions/{attempt_id}", status_code=204)
    def remove_favorite(attempt_id: str) -> Response:
        favorites.remove(attempt_id)
        return Response(status_code=204)

    return router
