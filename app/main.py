"""FastAPI 应用入口：分层组装 + 静态前端 + 可选访问口令。

作者：云程（这是一份礼物）
"""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import chat, convert as convert_api, digest, documents, feedback, settings as settings_api
from .config import Settings
from .db import Base, make_engine, make_session_factory, migrate_columns
from .services import domains
from .services.embeddings import EmbeddingClient
from .services.llm import LLMClient
from .services.retrieval import Retriever
from .version import __version__


def _static_dir() -> Path:
    """打包后前端文件在 _internal/app/static，源码运行时在 app/static。"""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "app" / "static"
    return Path(__file__).parent / "static"


STATIC_DIR = _static_dir()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.library_dir.mkdir(parents=True, exist_ok=True)
    # 转格式的成品目录跟着安装位置走，启动就建好，用户点"打开文件夹"不会是空地址
    settings.convert_dir.mkdir(parents=True, exist_ok=True)
    # 上次异常退出可能留下半截的上传缓存，启动时清掉（它只用于中转，不承载数据）
    tmp_dir = settings.upload_tmp_dir
    if tmp_dir.exists():
        for leftover in tmp_dir.glob("*"):
            try:
                leftover.unlink()
            except OSError:
                pass
    tmp_dir.mkdir(parents=True, exist_ok=True)
    # 转格式中转目录里的隔夜残件也顺手清掉（成品在「转格式」里，不动）
    try:
        from .services.convert import clean_stale_temp

        clean_stale_temp(tmp_dir / "转格式", hours=6)
    except Exception:
        pass

    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    migrate_columns(engine)
    session_factory = make_session_factory(engine)

    app = FastAPI(title=f"{settings.app_name} KnowAsk · 通用知识库 RAG 问答助手", version=__version__)
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.embedder = EmbeddingClient(settings)
    app.state.llm = LLMClient(settings)
    app.state.retriever = Retriever(
        refuse_threshold=settings.refuse_threshold,
        recall_k=settings.recall_k,
        topic_guard=settings.topic_guard,
        structural_guard=settings.structural_guard,
    )
    # 建索引（分词 + BM25 + 向量矩阵）以前卡在这儿，要一两秒（库大更久）。
    # 现在丢到后台线程：服务先把 /api/health 打开、窗口先进主界面，
    # 索引在背后建好；真有人抢在索引没建完时提问，search 会等它就绪。
    app.state.retriever.refresh_async(session_factory)

    @app.middleware("http")
    async def check_access_token(request: Request, call_next):
        token = settings.access_token
        if token and request.url.path.startswith("/api/"):
            provided = request.headers.get("X-Access-Token") or request.query_params.get("token")
            if provided != token:
                return JSONResponse({"detail": "访问口令错误"}, status_code=401)
        response = await call_next(request)
        # 界面文件（html/js/css）一律不缓存：覆盖安装后浏览器手里若是旧页面，
        # 用户就会"装了新版，看到的还是旧界面"——这是踩过的真实坑。
        if not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response

    app.include_router(documents.router)
    app.include_router(chat.router)
    app.include_router(feedback.router)
    app.include_router(settings_api.router)
    app.include_router(convert_api.router)
    app.include_router(digest.router)

    @app.get("/api/health")
    def health():
        return {
            "status": "ok",
            "version": __version__,
            "app_name": settings.app_name,
            "app_name_en": settings.app_name_en,
            "llm_mode": "mock" if settings.mock_llm else "api",
            "embedding_enabled": settings.embedding_enabled,
            # 前端顶栏要用：当前模型名、思考档位、是否已存 Key
            "model": settings.llm_model,
            "provider": settings.provider,
            "thinking": settings.thinking,
            "key_saved": bool(settings.llm_api_key),
            # 「关于」里要告诉用户文件到底存在哪：装到哪个盘由用户决定，不能写死
            "library_dir": str(settings.library_dir),
            "data_dir": str(settings.data_dir),
            "convert_dir": str(settings.convert_dir),
            # 当前识别到的领域包（通用永远在）+ 学到的库内别名：
            # 让用户知道"系统按哪个行业在理解资料、听懂了哪些叫法"
            "domains": domains.labels(),
            "aliases": domains.topic_aliases(),
        }

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


app = create_app()