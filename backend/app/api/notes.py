"""本机笔记导入及管理接口。"""

from typing import Annotated, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from backend.app.db.notes import NoteStore
from backend.app.domain.notes import MAX_DOCUMENT_BYTES, MAX_NOTE_LENGTH, NoteSummary
from backend.app.services.note_documents import DocumentError, import_document
from backend.app.services.notes import import_note


class NoteUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=MAX_NOTE_LENGTH)


def notes_routes(store: NoteStore, verify_session: Callable, refresh_questions: Callable) -> APIRouter:
    router = APIRouter(prefix="/v1/settings/notes", dependencies=[Depends(verify_session)])

    @router.get("")
    def list_notes() -> tuple[NoteSummary, ...]:
        return store.list()

    @router.post("")
    def upload_note(body: NoteUpload) -> NoteSummary:
        try:
            note, changed = import_note(store, body.name, body.text)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if changed:
            refresh_questions()
        return note

    @router.post("/documents")
    async def upload_document(request: Request, name: Annotated[str, Query(min_length=1, max_length=160)]) -> NoteSummary:
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_DOCUMENT_BYTES:
                raise HTTPException(status_code=413, detail="文档太大，请拆分为不超过 8 MB 的文件。")
            content.extend(chunk)
        try:
            note, changed = await run_in_threadpool(import_document, store, name, bytes(content))
        except DocumentError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if changed:
            refresh_questions()
        return note

    @router.delete("/{note_id}", status_code=204)
    def delete_note(note_id: str) -> Response:
        if not store.delete(note_id):
            raise HTTPException(status_code=404, detail="这份笔记已不存在。")
        refresh_questions()
        return Response(status_code=204)

    return router
