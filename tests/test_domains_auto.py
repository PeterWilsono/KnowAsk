"""0.6.20：按库自动装行业词表、章节名动态匹配、证据弱时按资料推断。"""
from __future__ import annotations

from app.models import DocDigest
from app.services import domains
from app.services.embeddings import EmbeddingClient
from app.services.ingestion import ingest_document
from app.services.rerank import Reranker
from app.services.retrieval import Retriever, RetrievedChunk


def test_autodetect_pharma_from_names_and_text():
    packs = domains.autodetect(
        ["3.示例膦酸产品市场推广-培训版终稿.pptx", "示例通窍颗粒_产品培训手册.docx"],
        ["本品用于绝经后女性骨质疏松，一次 50mg，疗程 12 个月，注意不良反应。"],
    )
    assert "pharma" in packs
    assert "general" in packs  # 通用层永远在，行业包只是往上加


def test_autodetect_ai_library():
    packs = domains.autodetect(
        ["示例AI (ExampleAI)我们在做什么.docx"],
        ["我们做的是 AI 伴侣，模型跑在本地，推理不上传，接口用向量检索知识库。"],
    )
    assert "ai" in packs


def test_autodetect_ignores_corporate_training():
    """企业的「培训手册」不该被当成教育行业，否则教育词表会乱给分。"""
    packs = domains.autodetect(
        ["员工培训手册.docx", "新员工入职指引.docx"],
        ["本次培训安排：签到、课程介绍、考试。",
         "培训内容包括岗位职责、考勤制度、薪酬发放。"],
    )
    assert "education" not in packs


def test_active_packs_merge_and_cache():
    old = domains.active_packs()
    old_alias = domains.topic_aliases()
    domains.set_library_aliases({})  # 别让上一条测试学到的别名影响这条
    try:
        domains.set_active({"general", "legal"})
        assert "违约责任" in domains.section_intent()
        assert domains.topic_aliases() == {}
        domains.set_active({"general"})
        assert "违约责任" not in domains.section_intent()
    finally:
        domains.set_active(old)
        domains.set_library_aliases(old_alias)


def test_section_overlap_scores_unlisted_heading():
    """「儿童用药」这种没写进任何词表的章节名，也要能被问题命中。"""
    r = Reranker()
    chunk = RetrievedChunk(
        chunk_id=1, document_id=1, document_name="产品手册.md",
        text="儿童酌减，具体遵医嘱。", score=0.02, section="儿童用药",
    )
    plain = RetrievedChunk(
        chunk_id=2, document_id=1, document_name="产品手册.md",
        text="儿童酌减，具体遵医嘱。", score=0.02, section="正文",
    )
    assert r.heuristic_score("儿童能吃吗", chunk) > r.heuristic_score("儿童能吃吗", plain)


def test_anchor_by_digest_tag():
    r = Retriever()
    r.doc_names = {1: "无名之城.docx", 2: "产品手册.docx"}
    r.doc_keywords = {1: {"奇幻小说", "失忆"}, 2: {"产品培训"}}
    assert r._anchor_docs("这个小说结局想说什么") == [1]
    # "产品""培训"都是通用词，不能拿来锚定
    assert r._anchor_docs("这个产品的价格是多少") == []


def test_chip_name_is_not_pharma():
    """「芯片」里有「片」，不能被当成药、更不能被剥成「芯」。"""
    from app.services.chunking import extract_product

    assert domains.name_is_pharma("芯片规格书.docx") is False
    assert extract_product("芯片规格书.docx") == "芯片规格书"
    # 真药名照旧剥盐根和剂型
    assert extract_product("枸橼酸示例必利片-安胃宁.md") == "示例必利"


def test_classify_doc_scores_and_threshold():
    packs, scores = domains.classify_doc(
        "示例膦酸片说明书.docx",
        "用于绝经后女性骨质疏松，一次 50mg，疗程 12 个月，注意不良反应。",
        ["骨质疏松", "双膦酸盐"],
    )
    assert "pharma" in packs and scores["pharma"] > 0

    # 一份普通的会议纪要，不该被认成任何行业
    packs2, _ = domains.classify_doc(
        "周会纪要.docx", "本周讨论了排期和人员安排，下周继续跟进。", ["会议", "排期"]
    )
    assert packs2 == []


def test_repeated_word_does_not_vote():
    """同一个词写一百遍只算一个词，不能靠重复把分数刷上去。"""
    packs, scores = domains.classify_doc("会议纪要.docx", "患者" * 100)
    assert "pharma" not in packs and scores["pharma"] == 1


def test_generic_words_do_not_vote():
    """「产品 / 系统 / 数据 / 报告」每个行业都写，不能拿它们判行业。"""
    packs, _ = domains.classify_doc("产品手册.docx", "产品 系统 数据 报告 客户 项目 方案")
    assert packs == []
    assert "ai" not in domains.autodetect(["产品介绍.pptx"], ["系统 数据 报告 客户"])


def test_single_weak_document_does_not_load_pack():
    """只有一份文件顺带提了两个行业词，不足以给全库装包。"""
    packs = domains.autodetect(["杂项.docx"], ["设备保养记录"])
    assert "industry" not in packs


def test_learn_aliases_from_file_names():
    """别名从文件名学：横杠/括号里那个短名字，通常就是员工嘴里的叫法。"""
    learned = domains.learn_aliases(
        ["枸橼酸示例必利片-安胃宁.md", "示例AI (ExampleAI)我们在做什么.docx"]
    )
    assert learned.get("安胃宁") == "示例必利"
    # 句子碎片、通用词不能变成别名
    assert "我们在做什么" not in learned
    assert all(len(k) <= 10 for k in learned)


def test_learn_aliases_from_body_text():
    """文件名只是"产品培训手册"这类体裁名时，靠正文里的「商品名：X」也能学到别名。

    这正是"换一个产品/行业还准不准"的关键：别名跟着库走，不写死在代码里。
    """
    learned = domains.learn_aliases_from_texts([
        ("产品培训手册.pdf", "本品商品名：安胃宁，通用名称：示例必利片。用法用量见下文。"),
    ])
    assert learned.get("安胃宁") == "示例必利"


def test_learn_aliases_bracket_expansion_and_noise():
    """括号展开（全称（简称））是高置信信号；行文括号、病名缩写不是别名。"""
    learned = domains.learn_aliases_from_texts([
        ("示例通窍颗粒.pdf", "示例通窍颗粒（通窍宁）用于急鼻渊。"),
    ])
    assert learned.get("通窍宁") == "示例通窍"

    noise = domains.learn_aliases_from_texts([
        ("示例科技合同.pdf", '甲方示例科技有限责任公司（以下简称"公司"）与乙方签署。'),
        ("示例必利片.pdf", "用于功能性消化不良（FD）的治疗。示例必利片（安胃宁）每次 5mg。"),
    ])
    assert "公司" not in noise and "FD" not in noise
    assert noise.get("安胃宁") == "示例必利"


def test_org_abbreviation_is_not_alias():
    """「公司简称：公司」这种是组织叫法，不能学成产品别名，否则"公司年假"会被带偏。"""
    learned = domains.learn_aliases_from_texts([
        ("示例必利片.pdf", "公司简称：公司。商品名：安胃宁，每次 5mg。"),
    ])
    assert "公司" not in learned
    assert learned.get("安胃宁") == "示例必利"


def test_route_form_and_book_title_are_not_aliases():
    """括号里的"口服""《中国药典》"不是产品叫法，学进去会让普通提问跑偏。"""
    learned = domains.learn_aliases_from_texts([
        ("示例膦酸片.pdf", "示例膦酸片（口服）每月一次。执行标准《中国药典》收录品种。"),
    ])
    assert "口服" not in learned
    assert "《中国药典》" not in learned


def test_page_bonus_isolated_by_document_domain():
    """同一个章节名，只有本行业的那份资料能吃到加成。"""
    r = Reranker()
    common = dict(
        chunk_id=1, document_id=1, document_name="某药说明书.md",
        text="一次 1 片，一日 3 次。", score=0.02, section="用法用量",
    )
    pharma = RetrievedChunk(**common, domain="pharma")
    plain = RetrievedChunk(**common, domain="")
    assert r.heuristic_score("这个药怎么吃", pharma) > r.heuristic_score("这个药怎么吃", plain)


def test_doc_domains_per_document(app, monkeypatch):
    """混合库：药资料认医药、AI 资料认 AI，互不串。"""
    settings = app.state.settings
    old = domains.active_packs()
    monkeypatch.setenv("DOMAIN_PACKS", "auto")
    domains.reset()
    try:
        with app.state.session_factory() as session:
            d1 = ingest_document(
                session, settings, "示例膦酸片说明书.md",
                "本品用于绝经后女性骨质疏松症。一次 50mg，一日一次，疗程 12 个月。"
                "常见不良反应为低钙血症，禁忌用于低钙血症患者。",
                "测试", EmbeddingClient(settings),
            )
            d2 = ingest_document(
                session, settings, "示例AI产品介绍.md",
                "示例 AI 是一个本地运行的 AI 伴侣，模型跑在本机，推理不上传。"
                "产品功能包括情绪系统、记忆系统与隐私存储。",
                "测试", EmbeddingClient(settings),
            )
            r = Retriever(refuse_threshold=0.12)
            r.refresh(session)
            assert r.doc_domains.get(d1.id) == "pharma"
            assert r.doc_domains.get(d2.id) == "ai"
            assert {"pharma", "ai"} <= r.domain_packs
            assert r.domain_report  # 逐份判定有记录，排障能看
    finally:
        domains.set_active(old)


def test_verification_question_detection():
    from app.services.rag import _is_verification

    assert _is_verification("这份资料里有没有写儿童用药")
    assert _is_verification("原文是否提到疗程")
    assert not _is_verification("有没有办法提高销量")
    assert not _is_verification("这个药儿童能吃吗")


def test_related_docs_by_shared_tags():
    """推断时要把同主题的其他资料也带上，别只盯一份。"""
    r = Retriever()
    r.doc_keywords = {
        1: {"示例通窍颗粒", "急性鼻窦炎"},
        2: {"示例通窍颗粒", "急性鼻窦炎", "用法用量"},
        3: {"AI伴侣", "情绪系统"},
    }
    assert r._related_docs([1]) == [2]
    assert r._related_docs([3]) == []


def test_weak_evidence_when_question_points_at_doc(app):
    """问某份资料的「结局」，正文里一个字都没有：不拒答，改为按这份资料推断。"""
    settings = app.state.settings
    with app.state.session_factory() as session:
        # 写长一点，让切块数超过 20（≤20 块会整份交给模型，走不到"锚定推断"这条）
        body = "\n\n".join(
            f"第{i}段：洛川站在白塔之巅，听见整座城的弦音。阿岚踏上观星台，风穿过她的发，"
            f"三年前的灾厄刚刚终结，婚礼定在明日，街上的灯一盏一盏亮起来，"
            f"远处的河面把光揉碎，人们举杯，反复说起那位把灾厄挡在城外的守夜人。"
            for i in range(1, 121)
        )
        doc = ingest_document(
            session, settings, "无名之城.md", body, "测试", EmbeddingClient(settings),
        )
        session.add(
            DocDigest(
                document_id=doc.id, status="ok", kind="文学创作",
                tags='["奇幻小说", "失忆"]', one_liner="奇幻小说",
            )
        )
        session.commit()

        r = Retriever(refuse_threshold=0.12)
        r.refresh(session)
        out = r.search_pipeline("这个小说结局到底想说什么", [], top_k=6, recall_k=50)
        assert out.refused is False
        assert out.evidence == "weak"
        assert out.anchored == [doc.id]
        assert out.top and all(c.document_id == doc.id for c in out.top)
