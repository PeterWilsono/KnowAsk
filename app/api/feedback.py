"""回答反馈接口：赞/踩 + 备注，为后续评测集迭代积累坏例。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..models import Feedback, Message
from ..schemas import FeedbackIn
from .deps import get_session

router = APIRouter(prefix="/api", tags=["feedback"])


@router.post("/messages/{message_id}/feedback")
def add_feedback(
    message_id: int,
    body: FeedbackIn,
    session: Session = Depends(get_session),
):
    if body.rating not in (1, -1):
        raise HTTPException(400, "rating 只能是 1 或 -1")
    if session.get(Message, message_id) is None:
        raise HTTPException(404, "消息不存在")
    fb = Feedback(message_id=message_id, rating=body.rating, comment=body.comment)
    session.add(fb)
    session.commit()
    return {"id": fb.id, "message_id": message_id, "rating": body.rating}