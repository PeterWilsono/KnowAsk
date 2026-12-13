"""ORM 模型：文档、分块、会话、消息、反馈。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _now() -> datetime:
    return datetime.now()


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    source: Mapped[str] = mapped_column(String(512), default="")
    # 分类：用户自己起的名字（产品资料 / 规章制度 / 技术文档…），空串代表未分类
    category: Mapped[str] = mapped_column(String(64), default="")
    # 备注：用户随手写的一句话（"2026 版，作废 2024 版"/"销售部口径"）。
    # 只给人和模型看，不参与切块；检索时按文件名/备注做一次加权。
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    chunks: Mapped[list["Chunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    digest: Mapped["DocDigest | None"] = relationship(
        back_populates="document", cascade="all, delete-orphan", uselist=False
    )


class DocDigest(Base):
    """一份资料的「读后摘要」：这是给「解读」页和主界面问题用的，不进检索。

    单独一张表、单独一条链路，是为了不污染问答：问答永远只拿原文段落，
    摘要只负责"这份文件讲什么"，两件事混在一起最容易出幻觉。
    """

    __tablename__ = "doc_digests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), unique=True
    )
    # "" 未读 / running 正在读 / ok 读好了 / fail 没读成
    status: Mapped[str] = mapped_column(String(16), default="")
    one_liner: Mapped[str] = mapped_column(Text, default="")
    # 点开卡片才看的详细解读：2~4 段，讲结构、结论、怎么用；正面只放一句话
    detail: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(24), default="")
    points: Mapped[str] = mapped_column(Text, default="[]")
    facts: Mapped[str] = mapped_column(Text, default="[]")
    tags: Mapped[str] = mapped_column(Text, default="[]")
    outline: Mapped[str] = mapped_column(Text, default="[]")
    questions: Mapped[str] = mapped_column(Text, default="[]")
    # 送进模型的字数、耗时、用的模型：让用户看得见这份摘要花了多少
    chars: Mapped[int] = mapped_column(Integer, default=0)
    seconds: Mapped[float] = mapped_column(Float, default=0)
    model: Mapped[str] = mapped_column(String(64), default="")
    # 内容指纹：文件没变就不重复解读，省 token
    sig: Mapped[str] = mapped_column(String(40), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    parsed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    document: Mapped[Document] = relationship(back_populates="digest")


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    # 结构化元数据：所属章节（用法用量/流程/费用…）、主题名、分类
    # 分类冗余到分块上，检索时不用 join documents 就能过滤
    section: Mapped[str] = mapped_column(String(64), default="")
    product: Mapped[str] = mapped_column(String(64), default="")
    category: Mapped[str] = mapped_column(String(64), default="")
    # 父子块：子块命中后，把整节原文交给模型，避免关键数字被拦腰截断
    parent_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 向量以 JSON 数组存储；小语料下全量取出用 numpy 算余弦即可
    embedding: Mapped[str | None] = mapped_column(Text, nullable=True)

    document: Mapped[Document] = relationship(back_populates="chunks")


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(255), default="新对话")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(16))  # user / assistant
    content: Mapped[str] = mapped_column(Text)
    sources_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class Feedback(Base):
    __tablename__ = "feedbacks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    rating: Mapped[int] = mapped_column(Integer)  # 1 赞 / -1 踩
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)