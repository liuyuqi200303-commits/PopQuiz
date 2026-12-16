"""暂停收藏流程等待用户决定，然后保存确认过的题目。"""

from typing import Literal, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, TypeAdapter

from backend.app.db.favorites import FavoriteStore
from backend.app.domain.favorites import DEFAULT_FOLDER_NAME, FavoriteQuestion

_FAVORITE = TypeAdapter(FavoriteQuestion)


class FavoriteDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approved: bool


class FavoriteState(TypedDict):
    item: dict
    approved: NotRequired[bool]


def build_favorite_workflow(store: FavoriteStore) -> StateGraph:
    def confirm(state: FavoriteState) -> dict:
        decision = interrupt(
            {"title": state["item"]["question"]["title"], "folder": DEFAULT_FOLDER_NAME},
            response_schema=FavoriteDecision,
        )
        return {"approved": decision.approved}

    def route(state: FavoriteState) -> Literal["save", "cancel"]:
        return "save" if state["approved"] else "cancel"

    def save(state: FavoriteState) -> dict:
        store.add(_FAVORITE.validate_python(state["item"]))
        return {}

    return (
        StateGraph(FavoriteState)
        .add_node("confirm", confirm)
        .add_node("save", save)
        .add_edge(START, "confirm")
        .add_conditional_edges("confirm", route, {"save": "save", "cancel": END})
        .add_edge("save", END)
    )
