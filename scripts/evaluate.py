"""检索质量评测：python scripts/evaluate.py

对 tests/eval_cases.json 中的用例逐条检索，统计：
- 文档命中率：top-k 中是否包含期望文档
- 关键词命中率：top-k 文本中是否覆盖期望关键词
两者都满足才算该用例通过。低于阈值时退出码为 1（可挂进 CI）。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.db import Base, make_engine, make_session_factory
from app.models import Document
from app.services.embeddings import EmbeddingClient
from app.services.ingestion import ingest_document
from app.services.retrieval import Retriever

THRESHOLD = 0.8


def main():
    settings = Settings()
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    embedder = EmbeddingClient(settings)

    with factory() as session:
        if session.query(Document).count() == 0:
            for path in sorted(settings.seeds_dir.glob("*.md")):
                ingest_document(
                    session, settings, path.name,
                    path.read_text(encoding="utf-8"), "示例", embedder,
                )
        retriever = Retriever()
        retriever.refresh(session)

    cases = json.loads((ROOT / "tests" / "eval_cases.json").read_text(encoding="utf-8"))
    passed = 0
    for case in cases:
        results = retriever.search(case["question"], settings.top_k)
        doc_hit = any(case["expect_doc"] in r.document_name for r in results)
        joined = "\n".join(r.text for r in results)
        kw_hit = all(kw in joined for kw in case["expect_keywords"])
        ok = doc_hit and kw_hit
        passed += ok
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {case['question']}  文档命中={doc_hit} 关键词命中={kw_hit}")

    rate = passed / len(cases)
    print(f"\n通过率：{passed}/{len(cases)} = {rate:.0%}（阈值 {THRESHOLD:.0%}）")
    sys.exit(0 if rate >= THRESHOLD else 1)


if __name__ == "__main__":
    main()