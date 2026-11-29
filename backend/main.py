"""FastAPI 앱.

실행: uvicorn backend.main:create_app --factory --reload
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api.assessments import router as assessments_router
from backend.api.concepts import router as concepts_router
from backend.api.dashboard import router as dashboard_router
from backend.api.lab_terminal import router as lab_terminal_router
from backend.api.labs import router as labs_router
from backend.api.llm import router as llm_router
from backend.api.notion import router as notion_router
from backend.api.reviews import router as reviews_router
from backend.database import init_db, make_engine, make_session_factory
from backend.models.concept import utcnow
from backend.services.lab_service import cleanup_orphans
from backend.services.lab_terminal import Tickets
from backend.services.llm_usage import DEFAULT_DAILY_LIMIT, LLMLimitReached, TrackedLLM
from integrations.labs.base import LabRuntime, LabRuntimeError
from integrations.labs.containerlab.runtime import containerlab_from_env
from integrations.llm import LLMProvider
from integrations.llm.claude import claude_from_env
from integrations.llm.gemini import gemini_from_env
from integrations.sources.notion import NotionClient, notion_from_env

DEFAULT_CONCEPTS_DIR = Path(__file__).resolve().parent.parent / "samples" / "concepts"
DEFAULT_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend" / "dist"
DEFAULT_SCENARIOS_DIR = Path(__file__).resolve().parent.parent / "lab_scenarios"
API_DOCS = ("/docs", "/docs/oauth2-redirect", "/redoc")  # FastAPI가 HTML로 주는 경로
log = logging.getLogger(__name__)


def create_app(
    database_url: str | None = None,
    concepts_dir: str | Path | None = None,
    llm: LLMProvider | None = None,
    frontend_dir: str | Path | None = None,
    notion: NotionClient | None = None,
    notion_database: str | None = None,
    lab_runtime: LabRuntime | None = None,
    scenarios_dir: str | Path | None = None,
    llm_daily_limit: int | None = None,
) -> FastAPI:
    engine = make_engine(database_url)
    init_db(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # 비정상 종료 대비: DB에서 끝났는데 남은 실습 컨테이너를 지우고, 시간 제한이 지난 실습을 정리한다
        try:
            with app.state.session_factory() as session:
                removed = cleanup_orphans(session, app.state.lab_runtime, utcnow())
            if removed:
                log.info("남은 실습을 정리했습니다: %s", ", ".join(removed))
        except LabRuntimeError as exc:  # Docker·Containerlab이 없어도 앱은 뜬다. 실습 API만 실패한다
            log.warning("실습 정리를 건너뜁니다: %s", exc)
        yield

    app = FastAPI(title="NetRecall Lab", lifespan=lifespan)
    app.state.session_factory = make_session_factory(engine)
    # .env 파일은 셸이 아니라 ~를 풀지 않으므로 여기서 홈 폴더로 바꾼다
    app.state.concepts_dir = Path(
        concepts_dir or os.environ.get("NETRECALL_CONCEPTS_DIR", DEFAULT_CONCEPTS_DIR)
    ).expanduser()
    # ANTHROPIC_API_KEY가 있으면 Claude, 없으면 Gemini. 둘 다 없으면 None: AI 기능만 503이고 나머지는 동작한다
    provider = llm or claude_from_env() or gemini_from_env()
    # 하루 호출 상한. 상한에 닿으면 AI API만 429다 (설계서 §C)
    app.state.llm_daily_limit = llm_daily_limit or int(
        os.environ.get("NETRECALL_LLM_DAILY_LIMIT") or DEFAULT_DAILY_LIMIT)
    app.state.llm = (TrackedLLM(provider, app.state.session_factory, app.state.llm_daily_limit)
                     if provider else None)
    # NOTION_TOKEN이 없으면 None: Notion 가져오기 API만 503이다
    app.state.notion = notion or notion_from_env()
    # 동기화할 Notion 데이터베이스 주소나 id. 없으면 POST /sync/notion만 503이다
    app.state.notion_database = notion_database or os.environ.get("NETRECALL_NOTION_DATABASE")
    # 실습 실행 환경. 만들 때는 아무것도 실행하지 않는다
    app.state.lab_runtime = lab_runtime or containerlab_from_env()
    app.state.scenarios_dir = Path(scenarios_dir or DEFAULT_SCENARIOS_DIR)
    # 웹 터미널: 1회용 발급표와 열린 터미널 수 (프로세스 메모리)
    app.state.terminal_tickets = Tickets()
    app.state.terminal_count = 0

    @app.exception_handler(LLMLimitReached)
    async def llm_limit_reached(request: Request, exc: LLMLimitReached) -> JSONResponse:
        return JSONResponse(status_code=429, content={"detail": str(exc)})

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(concepts_router)
    app.include_router(reviews_router)
    app.include_router(assessments_router)
    app.include_router(notion_router)
    app.include_router(labs_router)
    app.include_router(lab_terminal_router)
    app.include_router(dashboard_router)
    app.include_router(llm_router)

    # 빌드된 UI(frontend에서 npm run build)가 있으면 /에서 보여 준다. 위 API 경로가 먼저 매칭된다
    ui_dir = Path(frontend_dir or DEFAULT_FRONTEND_DIR)
    if ui_dir.is_dir():
        # 화면 경로(/labs 등)는 API 경로와 겹친다. 브라우저 주소창으로 연 요청(Accept: text/html)이면
        # API 대신 화면을 준다. 화면의 fetch는 Accept가 */*라 API로 간다.
        # Vary·no-cache가 없으면 브라우저가 캐시한 이 HTML을 같은 주소의 fetch에 그대로 돌려준다(확인함)
        @app.middleware("http")
        async def ui_routes(request: Request, call_next):
            path = request.url.path
            if (request.method == "GET" and "text/html" in request.headers.get("accept", "")
                    and path not in API_DOCS and not (ui_dir / path.lstrip("/")).is_file()):
                return FileResponse(ui_dir / "index.html", headers={"Vary": "Accept", "Cache-Control": "no-cache"})
            return await call_next(request)

        app.mount("/", StaticFiles(directory=ui_dir, html=True), name="ui")
    return app
