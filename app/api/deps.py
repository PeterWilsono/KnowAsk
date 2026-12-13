"""API 公共依赖。"""
from __future__ import annotations

from fastapi import Request


def get_session(request: Request):
    factory = request.app.state.session_factory
    session = factory()
    try:
        yield session
    finally:
        session.close()


def get_settings(request: Request):
    return request.app.state.settings


def get_retriever(request: Request):
    return request.app.state.retriever


def get_embedder(request: Request):
    return request.app.state.embedder


def get_llm(request: Request):
    return request.app.state.llm