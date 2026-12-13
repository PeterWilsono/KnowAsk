"""阈值校准小工具：打印每题精排 top1 分数，并网格搜索最佳拒答阈值。

用途：换了语料或评测集之后，用脚本重新确认 REFUSE_THRESHOLD 是否还合适，
不要凭感觉改。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.db import make_engine, make_session_factory
from app.services.query import rewrite
from app.services.rerank import Reranker
from app.services.retrieval import Retriever

CASES = sys.argv[1] if len(sys.argv) > 1 else "tests/eval_cases.json"

settings = Settings()
engine = make_engine(settings.database_url)
factory = make_session_factory(engine)
cases = json.loads((ROOT / CASES).read_text(encoding="utf-8"))
reranker = Reranker(settings)

with factory() as session:
    retriever = Retriever()
    retriever.refresh(session)
    known = retriever.products()
    rows = []
    for case in cases:
        history = case.get("history") or []
        question, drugs = rewrite(case["question"], history, known)
        if len(drugs) >= 2:
            recall = []
            for drug in sorted(drugs):
                recall.extend(retriever.search(question, 3, restrict_products={drug}))
        else:
            recall = retriever.search(question, 50, restrict_products=drugs or None)
        top = reranker.rerank(question, recall, 4)
        score = top[0].rank_score if top else 0.0
        rows.append((case["id"], bool(case.get("should_refuse")), score, case["question"]))

refuse = sorted([r for r in rows if r[1]], key=lambda r: -r[2])
normal = sorted([r for r in rows if not r[1]], key=lambda r: r[2])

print("\n应拒答（分数越低越好）：")
for i, _, s, q in refuse:
    print(f"  {s:.3f}  {i}  {q}")
print("\n正常题（按分数升序，最低的几道最容易被误杀）：")
for i, _, s, q in normal[:12]:
    print(f"  {s:.3f}  {i}  {q}")

if refuse and normal:
    print(f"\n拒答最高分 {refuse[0][2]:.3f} | 正常最低分 {normal[0][2]:.3f}")
    best = None
    for t in [x / 100 for x in range(1, 80)]:
        acc = sum(1 for r in refuse if r[2] < t) + sum(1 for r in normal if r[2] >= t)
        if best is None or acc > best[1]:
            best = (t, acc)
    print(f"最佳阈值 {best[0]:.2f} → {best[1]}/{len(rows)}")