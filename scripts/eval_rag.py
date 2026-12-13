"""RAG 检索评测：跑 tests/eval_cases.json，输出多维指标并存 JSON。

兼容新旧两种检索实现：
- 旧版：Retriever.search(question, top_k)
- 新版：Retriever.search_pipeline(question, history, top_k, recall_k)

用法：
    python scripts/eval_rag.py                 # 跑评测
    python scripts/eval_rag.py --save base.json  # 结果另存
"""
import argparse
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

TOP_K = 4
RECALL_K = 50
# 第 4 步引入精排后才启用；先设 0 表示"没有拒答阈值"
REFUSE_THRESHOLD = 0.0
# 评测语料：医药 50 题用的说明书已经移出发布包，放在测试夹具里
CORPUS_DIR = ROOT / "tests" / "fixtures" / "seeds"


def ensure_library(session, settings, embedder, corpus_dir=CORPUS_DIR):
    existing = {d.name for d in session.query(Document).all()}
    for path in sorted(Path(corpus_dir).glob("*.md")):
        if path.name not in existing:
            ingest_document(
                session, settings, path.name,
                path.read_text(encoding="utf-8"), "评测语料", embedder, "评测",
            )


def retrieve(retriever, question, history, use_pipeline):
    if use_pipeline:
        out = retriever.search_pipeline(question, history or [], TOP_K, RECALL_K)
        score = out.top[0].rank_score if out.top else 0.0
        return out.top, out.recall, score, out.rewritten, out.drugs, out.refused
    results = retriever.search(question, TOP_K)
    return results, results, 0.0, question, set(), False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", default="")
    ap.add_argument("--cases", default="tests/eval_cases.json", help="评测集路径")
    ap.add_argument("--corpus", default=str(CORPUS_DIR), help="评测语料目录（默认说明书夹具）")
    ap.add_argument("--guards", default="1", help="1=打开两道可选闸门（说明书场景）；0=关闭（通用资料）")
    ap.add_argument("--no-pipeline", action="store_true", help="强制用旧检索路径，跑基线")
    args = ap.parse_args()

    settings = Settings()
    # 用独立的评测库：用户自己的资料库不能混进来，否则分数没有意义
    eval_db = ROOT / "data" / "eval_rag.db"
    if eval_db.exists():
        eval_db.unlink()
    settings.database_url = f"sqlite:///{eval_db.as_posix()}"
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    embedder = EmbeddingClient(settings)
    corpus = Path(args.corpus)
    if not corpus.is_absolute():
        corpus = ROOT / corpus

    with factory() as session:
        ensure_library(session, settings, embedder, corpus)
        guards = args.guards not in {"0", "false", "no"}
        # 这套评测集是「产品说明书」场景，两道可选闸门在评测里打开
        retriever = Retriever(topic_guard=guards, structural_guard=guards)
        retriever.refresh(session)
        use_pipeline = (not args.no_pipeline) and hasattr(retriever, "search_pipeline")
        pipeline_mode = "NEW" if use_pipeline else "OLD"

        cases = json.loads((ROOT / args.cases).read_text(encoding="utf-8"))
        rows = []
        for c in cases:
            history = c.get("history") or []
            top4, recall50, top_score, rewritten, drugs, refused = retrieve(
                retriever, c["question"], history, use_pipeline
            )

            if c.get("should_refuse"):
                passed = bool(refused) if use_pipeline else (len(top4) == 0)
                rows.append({"id": c["id"], "type": c["type"], "question": c["question"],
                             "pass": bool(passed),
                             "detail": f"refused={refused} returned={len(top4)} score={top_score:.3f}"})
                continue

            doc_hit4 = any(c["expect_doc"] in r.document_name for r in top4)
            doc_hit50 = any(c["expect_doc"] in r.document_name for r in recall50)
            joined = "\n".join(r.text for r in top4)
            kw = c.get("expect_keywords") or []
            kw_hit = all(k in joined for k in kw) if kw else doc_hit4
            sec_hit = any(
                c["expect_doc"] in r.document_name and c.get("expect_section", "") in getattr(r, "section", "")
                for r in top4
            )
            passed = doc_hit4 and kw_hit
            rows.append({
                "id": c["id"], "type": c["type"], "question": c["question"],
                "pass": bool(passed), "doc@4": doc_hit4, "doc@50": doc_hit50,
                "kw": bool(kw_hit), "section": bool(sec_hit),
                "rewritten": rewritten, "drugs": sorted(drugs),
            })

    # 汇总
    by_type = {}
    for r in rows:
        by_type.setdefault(r["type"], []).append(r)
    summary = {"mode": pipeline_mode, "total": len(rows),
               "pass": sum(1 for r in rows if r["pass"]),
               "pass_rate": round(sum(1 for r in rows if r["pass"]) / len(rows), 4)}
    if use_pipeline:
        summary["recall@4"] = round(sum(1 for r in rows if r.get("doc@4")) / max(1, len([r for r in rows if "doc@4" in r])), 4)
        summary["recall@50"] = round(sum(1 for r in rows if r.get("doc@50")) / max(1, len([r for r in rows if "doc@50" in r])), 4)

    print(f"\n=== 模式：{pipeline_mode} ===")
    for t, rs in sorted(by_type.items()):
        ok = sum(1 for r in rs if r["pass"])
        print(f"  {t:12s} {ok}/{len(rs)}  {ok/len(rs):.0%}")
    print(f"  总计        {summary['pass']}/{summary['total']}  {summary['pass_rate']:.0%}")
    if use_pipeline:
        print(f"  Recall@4 {summary['recall@4']:.0%}   Recall@50 {summary['recall@50']:.0%}")

    fails = [r for r in rows if not r["pass"]]
    if fails:
        print("\n  未通过：")
        for r in fails:
            print(f"    [{r['id']}] {r['question'][:32]}  {r.get('detail','')}")

    if args.save:
        out = ROOT / "data" / args.save
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n  已保存：{out}")


if __name__ == "__main__":
    main()