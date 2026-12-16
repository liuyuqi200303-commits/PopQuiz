"""本地练习 API。"""

from secrets import compare_digest

from fastapi import APIRouter, Depends, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.app.services.practice import PracticeService
from backend.app.domain.models import ReviewResult

from .schemas import ApiError, CodeFeedbackRequest, GenerateQuestionsRequest, GenerateQuestionsResponse, ReviewRequest


def create_router(service: PracticeService, api_token: str) -> APIRouter:
    router = APIRouter()
    bearer = HTTPBearer(auto_error=False)

    def require_token(auth: HTTPAuthorizationCredentials | None = Security(bearer)) -> None:
        if not api_token:
            raise HTTPException(status_code=503, detail="未配置 POPQUIZ_API_TOKEN")
        if auth is None or not compare_digest(auth.credentials.encode(), api_token.encode()):
            raise HTTPException(
                status_code=401, detail="PopQuiz API 访问令牌无效",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @router.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @router.post(
        "/v1/questions/generate", dependencies=[Depends(require_token)],
        responses={502: {"model": ApiError}, 503: {"model": ApiError}},
    )
    def generate(body: GenerateQuestionsRequest) -> GenerateQuestionsResponse:
        return GenerateQuestionsResponse(questions=service.generate_questions(body.goal))

    @router.post(
        "/v1/reviews", dependencies=[Depends(require_token)],
        responses={502: {"model": ApiError}, 503: {"model": ApiError}},
    )
    def review(body: ReviewRequest) -> ReviewResult:
        if body.assessment_mode == "open":
            return service.review_open_answer(body.question, body.reference, body.answer, body.rubric)
        if body.verify_reference:
            return service.review_with_verified_reference(body.question, body.reference, body.answer, tags=body.tags)
        return service.review(body.question, body.reference, body.answer)

    @router.post("/v1/code/review", dependencies=[Depends(require_token)])
    def review_code(body: CodeFeedbackRequest) -> ReviewResult:
        if body.passed > body.total or len(body.public_examples) > body.total:
            raise HTTPException(status_code=422, detail="判题统计无效。")
        return service.review_code(body.model_dump(exclude_none=True))

    return router
