"""问答接口（SSE 流式）与会话管理。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..models import Conversation, Message
from ..schemas import ChatRequest, StopRequest
from ..services.rag import answer_stream, request_stop
from .deps import get_embedder, get_llm, get_retriever, get_session, get_settings

router = APIRouter(prefix="/api", tags=["chat"])


@router.post("/chat")
def chat(
    req: ChatRequest,
    session: Session = Depends(get_session),
    settings=Depends(get_settings),
    retriever=Depends(get_retriever),
    embedder=Depends(get_embedder),
    llm=Depends(get_llm),
):
    stream = answer_stream(
        session, settings, retriever, embedder, llm,
        req.question.strip(), req.conversation_id, categories=req.categories,
        request_id=req.request_id, followup_from=req.followup_from,
    )
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/chat/stop")
def chat_stop(req: StopRequest):
    """停止生成：只置一个标记，生成循环下一个片段就会跳出。
    不杀线程、不重启服务，已经写出来的内容照常保留。"""
    request_stop(req.request_id)
    return {"stopping": True}


@router.get("/conversations")
def list_conversations(session: Session = Depends(get_session)):
    convs = (
        session.query(Conversation).order_by(Conversation.id.desc()).limit(50).all()
    )
    return [
        {"id": c.id, "title": c.title, "created_at": c.created_at.isoformat(timespec="seconds")}
        for c in convs
    ]


@router.get("/conversations/{conv_id}/messages")
def get_messages(conv_id: int, session: Session = Depends(get_session)):
    if session.get(Conversation, conv_id) is None:
        raise HTTPException(404, "会话不存在")
    msgs = (
        session.query(Message)
        .filter(Message.conversation_id == conv_id)
        .order_by(Message.id)
        .all()
    )
    return [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "sources": json.loads(m.sources_json or "[]"),
            "created_at": m.created_at.isoformat(timespec="seconds"),
        }
        for m in msgs
    ]


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: int, session: Session = Depends(get_session)):
    conv = session.get(Conversation, conv_id)
    if conv is None:
        raise HTTPException(404, "会话不存在")
    session.delete(conv)
    session.commit()
    return {"deleted": conv_id}