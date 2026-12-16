"""个人收藏的共享服务，供网页和桌面调用。"""

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
import sqlite3
from threading import Lock
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command
from langsmith import tracing_context

from backend.app.db.favorites import FavoriteStore
from backend.app.domain.favorites import DEFAULT_FOLDER_NAME, FavoriteQuestion
from backend.app.workflows.favorites import build_favorite_workflow


@dataclass(frozen=True)
class PendingFavorite:
    request_id: str
    title: str
    folder: str = DEFAULT_FOLDER_NAME


class FavoriteService:
    def __init__(self, store: FavoriteStore, checkpoint: Path) -> None:
        self.store = store
        self.checkpoint = checkpoint
        self._workflow = build_favorite_workflow(store)
        self._lock = Lock()

    @contextmanager
    def _graph(self):
        with self._lock, closing(sqlite3.connect(self.checkpoint, check_same_thread=False)) as connection:
            saver = SqliteSaver(connection, serde=JsonPlusSerializer(allowed_msgpack_modules=None))
            with tracing_context(enabled=False):
                yield self._workflow.compile(checkpointer=saver)

    def begin(self, item: FavoriteQuestion) -> PendingFavorite:
        request_id = uuid4().hex
        config = {"configurable": {"thread_id": request_id}}
        with self._graph() as graph:
            graph.invoke({"item": asdict(item)}, config, durability="sync")
        return PendingFavorite(request_id, item.question.title)

    def finish(self, request_id: str, approved: bool) -> bool:
        config = {"configurable": {"thread_id": request_id}}
        with self._graph() as graph:
            snapshot = graph.get_state(config)
            if "item" not in snapshot.values:
                raise LookupError(request_id)
            if "approved" not in snapshot.values:
                graph.invoke(Command(resume={"approved": approved}), config, durability="sync")
            elif snapshot.next:
                graph.invoke(None, config, durability="sync")
            return self.store.contains(snapshot.values["item"]["attempt_id"])

    def remove(self, attempt_id: str) -> None:
        with self._lock:
            self.store.remove(attempt_id)
