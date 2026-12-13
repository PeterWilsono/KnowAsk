"""命令行载入示例知识库：python scripts/seed.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.config import Settings
from app.db import Base, make_engine, make_session_factory
from app.models import Document
from app.services.embeddings import EmbeddingClient
from app.services.ingestion import ingest_document


def main():
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    embedder = EmbeddingClient(settings)
    with factory() as session:
        existing = {d.name for d in session.query(Document).all()}
        for path in sorted(settings.seeds_dir.glob("*.md")):
            if path.name in existing:
                print(f"跳过（已存在）：{path.name}")
                continue
            doc = ingest_document(
                session, settings, path.name,
                path.read_text(encoding="utf-8"), "示例（公开说明书）", embedder,
            )
            print(f"已入库：{doc.name}（{len(doc.chunks)} 块）")


if __name__ == "__main__":
    main()