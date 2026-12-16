"""网页知识卡组管理。"""

from typing import Callable

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.db.flashcards import FlashcardStore
from backend.app.services.practice import PracticeService
from backend.app.services.scheduler import PracticeScheduler


class FlashcardInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    topic: str = Field(default="", max_length=160)
    note_id: str = Field(default="", max_length=128)
    vocabulary_only: bool = False

    @model_validator(mode="after")
    def one_source(self) -> "FlashcardInput":
        if bool(self.topic) == bool(self.note_id):
            raise ValueError("请选择一个知识卡来源。")
        return self


def flashcard_routes(
    store: FlashcardStore, practice: PracticeService, scheduler: PracticeScheduler, verify_session: Callable,
) -> APIRouter:
    router = APIRouter(prefix="/v1/settings/flashcards", dependencies=[Depends(verify_session)])

    def summary(deck) -> dict:
        return {"label": deck.label, "count": len(deck.cards)} if deck else {"label": "", "count": 0}

    @router.get("")
    def current() -> dict:
        return summary(store.load())

    @router.post("")
    def generate(body: FlashcardInput) -> dict:
        deck = practice.create_flashcards(**body.model_dump())
        store.save(deck)
        scheduler.refresh_questions(exercise_type="flashcard")
        return summary(deck)

    return router
