"""数据库连接与会话管理（SQLAlchemy 2.0）。"""
from __future__ import annotations

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(database_url: str):
    kwargs = {}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(database_url, **kwargs)


def make_session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# 增量建列：老库直接 ALTER 补列，用户不用删库重来
_ADDED_COLUMNS = {
    "chunks": {
        "section": "VARCHAR(64) DEFAULT ''",
        "product": "VARCHAR(64) DEFAULT ''",
        "parent_text": "TEXT",
        "category": "VARCHAR(64) DEFAULT ''",
    },
    "documents": {
        "category": "VARCHAR(64) DEFAULT ''",
        "note": "TEXT DEFAULT ''",
    },
    "doc_digests": {
        "detail": "TEXT DEFAULT ''",
        "facts": "TEXT DEFAULT '[]'",
    },
}


def migrate_columns(engine) -> None:
    """给已存在的表补新列（SQLite / MySQL 都支持 ADD COLUMN）。"""
    insp = inspect(engine)
    for table, cols in _ADDED_COLUMNS.items():
        if not insp.has_table(table):
            continue
        existing = {c["name"] for c in insp.get_columns(table)}
        missing = {k: v for k, v in cols.items() if k not in existing}
        if not missing:
            continue
        with engine.begin() as conn:
            for name, ddl in missing.items():
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))