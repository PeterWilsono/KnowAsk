"""Pydantic 请求 / 响应模型。"""
from __future__ import annotations

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: int | None = None
    # 只在选中的分类里检索；不传或空列表 = 全库
    categories: list[str] | None = None
    # 客户端生成的一次性标识：点「停止」时用它找到正在生成的那条流
    request_id: str | None = None
    # 点答案下面的「接着问」时带上：上一条回答的消息编号。
    # 有它就不再重新检索——追问本来就是顺着刚才那份资料往下问的，
    # 重新检索反而会把"「效果」能再详细说说吗"这种话当成新问题拒答掉。
    followup_from: int | None = None


class StopRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=64)


class DocumentOut(BaseModel):
    id: int
    name: str
    source: str
    category: str = ""
    chunk_count: int
    created_at: str


class SourceOut(BaseModel):
    index: int
    document_id: int
    document_name: str
    chunk_id: int
    category: str = ""
    text: str
    score: float


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    sources: list[SourceOut] = []
    created_at: str


class ConversationOut(BaseModel):
    id: int
    title: str
    created_at: str


class FeedbackIn(BaseModel):
    rating: int = Field(ge=-1, le=1)
    comment: str = ""