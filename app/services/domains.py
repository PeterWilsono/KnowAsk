"""领域包：把"某个行业的行话"集中在这里，核心代码保持通用。

为什么要拆出来：这个软件最早是给药品说明书做的，词表里混进了很多药名、
"用法用量""不良反应"这类章节名。改成通用知识库后，这些词对普通资料
（制度、合同、报表、论文）不只是没用，还会干扰打分——所以它们不该写死在
检索逻辑里，而是当成"可选插件"。

怎么决定装哪几个包（从便宜到贵）：
1. 环境变量 DOMAIN_PACKS 写死（排障、评测用）；
2. 默认 auto：入库/刷新索引时看一眼库里的文件——文件名、正文抽样里
   命中哪个行业的特征词够多，就自动装哪个包。库里既有药又有 AI 资料，
   两个包会同时生效，互不打架；
3. 通用包 general 永远在，行业包只往上加，不替换。

这样用户不用懂"领域包"是什么，也不用配环境变量：放什么资料，就按什么行业理解。
加一个新行业只要在下面 PACKS 里加一项，核心代码一行都不用动。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache

GENERAL = "general"
PHARMA = "pharma"
AI = "ai"
EDUCATION = "education"
INDUSTRY = "industry"
LEGAL = "legal"
FINANCE = "finance"
HR = "hr"


# ---------------------------------------------------------------- 通用层（永远加载）
SECTION_INTENT: dict[str, tuple[str, ...]] = {
    "流程": ("流程", "步骤", "怎么走", "怎么办", "找谁", "审批", "提交", "办理", "走哪"),
    "制度": ("制度", "规定", "政策", "要求", "允许", "禁止", "标准", "规范"),
    "费用": ("费用", "多少钱", "报销", "预算", "成本", "价格", "税率", "发票", "报账"),
    "时间": ("时间", "期限", "多久", "什么时候", "截止", "周期", "工作日", "几天"),
    "联系人": ("联系人", "负责人", "找谁", "对接", "电话", "邮箱", "谁负责"),
    "风险": ("风险", "注意什么", "坑", "问题", "影响", "失败", "异常"),
    "参数": ("参数", "规格", "配置", "性能", "功耗", "功率", "续航", "容量", "重量", "尺寸", "型号", "多大"),
    "兼容": ("兼容", "支持", "系统", "版本", "接口", "适配"),
    "售后": ("售后", "保修", "维修", "报修", "退换"),
    "住宿": ("住宿", "酒店", "房费", "每晚"),
    "交通": ("交通", "机票", "高铁", "打车", "差旅"),
    "合同": ("合同", "协议", "条款", "甲方", "乙方", "违约", "续签"),
    "考核": ("考核", "绩效", "指标", "评分", "KPI"),
    "培训": ("培训", "课程", "学习", "考试"),
    "年假规定": ("年假", "请假", "休假", "假期", "调休", "几天"),
    "权限": ("权限", "角色", "账号", "授权", "审批人"),
    "数据": ("数据", "字段", "口径", "统计", "报表", "指标"),
    "安全": ("安全", "合规", "隐私", "加密", "备份"),
    "职责": ("职责", "负责什么", "做什么", "岗位", "分工"),
    "目标": ("目标", "目的", "要做到", "指标", "完成度"),
    "结论": ("结论", "结果", "最后", "总结", "落点"),
}

SYNONYMS: dict[str, tuple[str, ...]] = {
    "报账": ("报销", "费用"),
    "报销": ("费用", "发票"),
    "请假": ("假期", "休假", "年假"),
    "年假": ("年休假", "带薪年假"),
    "调休": ("加班", "补休"),
    "涨工资": ("调薪", "薪资调整"),
    "工资": ("薪资",),
    "合同": ("协议",),
    "违约": ("违约责任", "赔偿"),
    "发票": ("票据", "报销"),
    "附件": ("材料", "随附"),
    "多久": ("期限", "周期", "工作日"),
    "谁批": ("审批", "负责人"),
    "截止": ("截止日期", "期限"),
    "价钱": ("价格", "费用"),
    "多少钱": ("费用", "价格", "预算"),
    "咋办": ("怎么办", "流程"),
    "咋": ("怎么",),
    "为啥": ("原因", "为什么"),
    "靠不靠谱": ("可靠", "风险", "验证"),
}

STRUCTURAL_FIELDS: dict[str, tuple[str, ...]] = {
    "编号": ("编号", "文号", "No.", "No"),
    "版本": ("版本", "版次", "修订"),
    "生效日期": ("生效", "施行"),
    "有效期": ("有效期", "截止"),
    "金额": ("金额", "元", "万元"),
    "联系人": ("联系人", "负责人", "电话"),
    "附件": ("附件", "附录"),
    "发票": ("发票", "票据"),
}

DIGEST_KINDS: dict[str, tuple[str, ...]] = {
    "制度流程": ("制度", "办法", "规定", "流程", "细则", "规范", "守则", "审批"),
    "合同协议": ("合同", "协议", "条款", "甲方", "乙方"),
    "报告方案": ("报告", "方案", "总结", "计划", "复盘", "分析", "汇报"),
    "文学创作": ("小说", "正文", "章节", "他说", "她说"),
}


# ---------------------------------------------------------------- 行业层
@dataclass(frozen=True)
class Pack:
    key: str
    label: str
    # 自动识别用的特征词：文件名里出现算重（×3），正文抽样里出现算轻（×1）
    detect: tuple[str, ...]
    section_intent: dict[str, tuple[str, ...]] = field(default_factory=dict)
    synonyms: dict[str, tuple[str, ...]] = field(default_factory=dict)
    topic_aliases: dict[str, str] = field(default_factory=dict)
    structural: dict[str, tuple[str, ...]] = field(default_factory=dict)
    digest_kinds: dict[str, tuple[str, ...]] = field(default_factory=dict)
    name_prefixes: tuple[str, ...] = ()
    name_suffixes: tuple[str, ...] = ()
    out_of_scope: tuple[str, ...] = ()


PHARMA_PACK = Pack(
    key=PHARMA,
    label="医药",
    detect=(
        "药品", "药学", "制药", "药业", "用药", "临床", "患者", "适应症", "用法用量",
        "不良反应", "禁忌", "剂量", "疗程", "片剂", "颗粒", "胶囊", "注射液", "口服",
        "说明书", "国药准字", "医院", "医生", "处方", "肿瘤", "骨质疏松", "鼻炎", "化疗",
    ),
    section_intent={
        "用法用量": ("用法", "用量", "怎么吃", "怎么服", "服用", "口服", "冲服", "温水",
                     "开水", "吃多少", "几片", "几袋", "几次", "剂量", "一次", "一天",
                     "每日", "空腹", "饭前", "饭后"),
        "适应症": ("治什么", "治啥", "适应症", "主治", "用于", "有什么用", "管什么", "干什么"),
        "不良反应": ("不良反应", "副作用", "不舒服", "反应"),
        "禁忌": ("禁忌", "禁用", "不能用", "不能吃", "哪些人不能"),
        "注意事项": ("注意", "慎用", "小心", "提醒", "皮试", "疗程", "长期", "停药",
                     "过量", "监测"),
        "药物相互作用": ("相互作用", "一起吃", "合用", "配伍", "同服"),
        "药理作用": ("药理", "机制", "原理", "怎么起效", "作用机制", "受体", "成分"),
        "规格": ("规格", "多少毫克", "含量", "一片多少", "每片"),
        "心脏安全性": ("心脏", "QT", "心律失常", "猝死"),
    },
    synonyms={
        "犯困": ("嗜睡",), "困": ("嗜睡",), "想睡": ("嗜睡",),
        "拉肚子": ("腹泻", "稀便"), "胃疼": ("腹痛", "胃痛"),
        "心慌": ("心悸", "心动过速"), "心跳快": ("心悸", "心动过速"),
        "副作用": ("不良反应",), "口干": ("口渴", "口干"),
        "忌口": ("禁忌",), "不能吃": ("禁用", "禁忌"),
        "能吃吗": ("禁用", "慎用"),
        # 口语问法 → 说明书里的书面说法（"吃多久需要复查"vs"持续使用一段时间后评价"）
        "复查": ("复诊", "随访", "评价", "改善情况"),
        "吃多久": ("疗程", "持续使用", "一段时间"),
        "还吃": ("停药", "继续服药", "疗程"),
    },
    # 商品名/别名不写死在这里：每个库卖什么、叫什么，只有用户的文件知道。
    # 别名在建立索引时从文件名和正文里学（learn_aliases / learn_aliases_from_texts），
    # 换一个库、换一个产品就重新学一遍。
    structural={
        "英文名": ("英文", "English"),
        "英文名称": ("英文", "English"),
        "疗程": ("疗程",),
        "处方药": ("处方", "OTC"),
        "非处方药": ("非处方", "OTC"),
        "批准文号": ("批准文号", "国药准字"),
        "贮藏": ("贮藏", "储藏", "保存"),
        "医保": ("医保",),
    },
    digest_kinds={"产品资料": ("说明书", "适应症", "用法用量", "规格", "成分")},
    name_prefixes=(
        "枸橼酸", "盐酸", "硫酸", "酒石酸", "马来酸", "甲磺酸",
        "富马酸", "醋酸", "磷酸", "琥珀酸",
    ),
    name_suffixes=(
        "口腔崩解片", "口崩片", "缓释片", "控释片", "分散片", "肠溶片", "薄膜衣片",
        "片", "颗粒", "软胶囊", "胶囊", "口服液", "糖浆", "注射液", "滴丸", "喷雾剂",
    ),
    out_of_scope=(
        "阿司匹林", "二甲双胍", "布洛芬", "对乙酰氨基酚", "头孢类抗生素", "头孢",
        "奥美拉唑", "华法林", "胰岛素", "辛伐他汀", "氨氯地平", "缬沙坦",
        "左氧氟沙星", "阿莫西林", "地塞米松", "泼尼松", "雷贝拉唑", "兰索拉唑",
        "氯吡格雷", "阿托伐他汀", "瑞舒伐他汀", "格列美脲", "格列齐特", "阿卡波糖",
        "西格列汀", "厄贝沙坦", "美托洛尔", "硝苯地平", "呋塞米", "螺内酯",
        "地高辛", "胺碘酮",
    ),
)

AI_PACK = Pack(
    key=AI,
    label="人工智能 / 软件",
    detect=(
        "AI", "人工智能", "大模型", "模型", "算法", "训练", "推理", "智能体", "Agent",
        "LLM", "prompt", "提示词", "微调", "向量", "检索", "知识库", "RAG", "GPU",
        "算力", "API", "接口", "部署", "系统", "产品", "架构",
    ),
    section_intent={
        "产品功能": ("功能", "能做什么", "模块", "能力", "场景", "用途", "亮点"),
        "技术架构": ("架构", "技术栈", "框架", "原理", "实现", "怎么做的", "组件", "链路"),
        "模型与算法": ("模型", "算法", "训练", "微调", "准确率", "效果", "参数", "推理"),
        "数据": ("数据", "语料", "样本", "标注", "数据集", "清洗", "口径"),
        "部署与性能": ("部署", "上线", "性能", "延迟", "并发", "显存", "算力", "成本", "响应"),
        "接入方式": ("怎么用", "接入", "上手", "操作", "API", "接口", "配置", "调用"),
        "定价": ("价格", "收费", "套餐", "付费", "免费", "订阅", "报价"),
        "对比": ("对比", "区别", "优势", "劣势", "竞品", "比什么", "差异"),
        "安全与合规": ("安全", "隐私", "合规", "权限", "脱敏", "审计", "备案"),
        "规划": ("规划", "路线图", "版本", "迭代", "下一步", "计划"),
    },
    synonyms={
        "大模型": ("模型", "LLM"),
        "跑不动": ("性能", "显存", "算力"),
        "准不准": ("准确率", "效果", "评测"),
        "犯错": ("幻觉", "错误", "准确率"),
        "接口": ("API",),
        "上线": ("部署", "发布"),
        "多少钱": ("价格", "收费", "成本"),
    },
    structural={"版本": ("版本", "v1", "V1"), "接口": ("API", "接口")},
)

EDU_PACK = Pack(
    key=EDUCATION,
    label="教育 / 培训",
    detect=(
        "课程", "教学", "学生", "教师", "学期", "考试", "学分", "招生", "年级",
        "班级", "教案", "培养方案", "作业", "课堂", "学校", "教材",
    ),
    section_intent={
        "课程目标": ("目标", "培养目标", "学完", "掌握", "能力要求"),
        "课程内容": ("内容", "章节", "知识点", "大纲", "讲什么", "安排"),
        "课时学分": ("课时", "学时", "学分", "周次", "排课"),
        "考核方式": ("考核", "考试", "成绩", "评分", "作业", "平时分", "及格"),
        "教学安排": ("安排", "进度", "计划", "上课", "地点", "时间"),
        "招生对象": ("招生", "对象", "条件", "报名", "名额", "资格"),
        "教材资料": ("教材", "参考书", "资料", "课件", "讲义"),
        "学籍管理": ("学籍", "休学", "复学", "转专业", "毕业", "学位"),
    },
    synonyms={
        "几节课": ("课时", "学时"),
        "好不好过": ("考核", "及格", "通过率"),
        "挂科": ("不及格", "补考"),
        "讲课": ("教学", "授课"),
    },
    structural={"学分": ("学分",), "学时": ("学时", "课时"), "开课时间": ("开课", "上课时间")},
)

INDUSTRY_PACK = Pack(
    key=INDUSTRY,
    label="工业 / 制造",
    detect=(
        "设备", "工艺", "产线", "车间", "生产", "制造", "故障", "维护", "保养",
        "质检", "产能", "能耗", "工装", "物料", "安全规程", "操作规",
    ),
    section_intent={
        "设备参数": ("参数", "型号", "功率", "电压", "流量", "压力", "温度", "转速", "精度"),
        "操作规程": ("操作", "怎么开", "开机", "关机", "步骤", "规程", "作业指导"),
        "工艺条件": ("工艺", "配方", "条件", "参数设置", "节拍", "工序"),
        "维护保养": ("维护", "保养", "润滑", "点检", "更换周期", "检修"),
        "故障处理": ("故障", "报警", "异常", "排查", "维修", "怎么修", "停机"),
        "质量检验": ("质检", "检验", "合格", "不良", "抽样", "标准", "公差"),
        "安全规范": ("安全", "防护", "劳保", "危险", "应急", "事故"),
        "产能能耗": ("产能", "产量", "效率", "能耗", "节拍", "OEE"),
    },
    synonyms={
        "坏了": ("故障", "异常", "报警"),
        "怎么修": ("维修", "故障处理", "排查"),
        "多久保养": ("保养周期", "维护", "点检"),
        "一天能做多少": ("产能", "产量"),
    },
    structural={"型号": ("型号", "Model"), "额定功率": ("额定功率", "功率")},
)

LEGAL_PACK = Pack(
    key=LEGAL,
    label="法律 / 合同",
    detect=(
        "合同", "协议", "条款", "甲方", "乙方", "违约", "赔偿", "诉讼", "仲裁",
        "管辖", "保密", "知识产权", "法律", "法规", "责任", "解除",
    ),
    section_intent={
        "主体": ("甲方", "乙方", "主体", "当事人", "签署方"),
        "权利义务": ("权利", "义务", "职责", "应当", "不得", "有权"),
        "价款支付": ("价款", "金额", "付款", "结算", "发票", "税率", "账期"),
        "履行期限": ("期限", "交付", "工期", "履行", "有效期", "续签"),
        "违约责任": ("违约", "赔偿", "罚则", "滞纳金", "损失"),
        "保密": ("保密", "商业秘密", "不得披露"),
        "知识产权": ("知识产权", "著作权", "专利", "商标", "成果归属"),
        "争议解决": ("争议", "诉讼", "仲裁", "管辖", "法院"),
        "解除终止": ("解除", "终止", "退约", "提前终止"),
        "生效": ("生效", "签署", "盖章", "附件"),
    },
    synonyms={
        "毁约": ("违约", "解除"),
        "赔多少": ("赔偿", "违约金"),
        "打官司": ("诉讼", "管辖", "法院"),
        "告谁": ("管辖", "被告", "主体"),
    },
    structural={"合同编号": ("合同编号", "编号"), "签订日期": ("签订", "签署日期")},
)

FINANCE_PACK = Pack(
    key=FINANCE,
    label="财务 / 会计",
    detect=(
        "财务", "会计", "报表", "预算", "成本", "利润", "税", "发票", "报销",
        "审计", "科目", "现金流", "资产负债", "折旧", "毛利",
    ),
    section_intent={
        "收入成本": ("收入", "成本", "毛利", "营收", "单价", "成本构成"),
        "利润": ("利润", "净利", "毛利", "利润率", "亏损"),
        "预算": ("预算", "编制", "额度", "执行率", "超支"),
        "现金流": ("现金流", "回款", "账期", "应收", "应付"),
        "资产负债": ("资产", "负债", "所有者权益", "存货", "固定资产"),
        "税务": ("税", "税率", "增值税", "所得税", "抵扣", "发票"),
        "费用报销": ("报销", "费用", "差旅", "发票", "标准", "审批"),
        "审计": ("审计", "盘点", "对账", "凭证", "底稿"),
    },
    synonyms={
        "赚多少": ("利润", "毛利", "净利"),
        "花多少": ("成本", "费用", "支出"),
        "欠款": ("应收", "回款", "账期"),
        "交多少税": ("税率", "增值税", "所得税"),
    },
    structural={"金额": ("金额", "元"), "税率": ("税率", "%")},
)

HR_PACK = Pack(
    key=HR,
    label="人力 / 行政",
    detect=(
        "招聘", "入职", "转正", "考勤", "薪酬", "绩效", "社保", "离职", "晋升",
        "员工", "岗位", "人事", "劳动合同", "试用期",
    ),
    section_intent={
        "招聘": ("招聘", "岗位", "JD", "面试", "录用", "背调", "名额"),
        "入职": ("入职", "报到", "材料", "体检", "工牌", "账号开通"),
        "试用转正": ("试用期", "转正", "考核", "延长", "答辩"),
        "考勤": ("考勤", "打卡", "迟到", "请假", "加班", "调休", "外勤"),
        "薪酬": ("薪酬", "工资", "薪资", "奖金", "补贴", "发放", "个税"),
        "绩效": ("绩效", "考核", "评级", "目标", "面谈", "晋升"),
        "社保公积金": ("社保", "公积金", "缴纳", "基数", "比例"),
        "离职": ("离职", "辞职", "交接", "解除", "补偿"),
    },
    synonyms={
        "转正": ("试用期", "转正考核"),
        "请假": ("假期", "休假", "考勤"),
        "扣钱": ("考勤", "绩效", "薪酬"),
        "五险一金": ("社保", "公积金"),
        "走人": ("离职", "辞职", "交接"),
    },
    structural={"试用期": ("试用期",), "社保基数": ("社保基数", "缴纳基数")},
)

PACKS: dict[str, Pack] = {
    PHARMA: PHARMA_PACK,
    AI: AI_PACK,
    EDUCATION: EDU_PACK,
    INDUSTRY: INDUSTRY_PACK,
    LEGAL: LEGAL_PACK,
    FINANCE: FINANCE_PACK,
    HR: HR_PACK,
}

# 行业识别不再用"总分过线"（旧版 6 分制已废弃）：问题是总分会被长文档和
# 通用词刷上去，而且同一个词在文件名和正文各算一次。现在按"不同词数 + 几份
# 资料投票"判断，规则写在 classify_doc / autodetect 里。
# 单字行业词（"片"）故意不收进 detect，否则"芯片规格书"会被认成医药。

_active: frozenset[str] | None = None
# 从当前这个知识库的文件名里学到的"商品名 → 通用名"。换库就重新学，
# 代码里不写任何具体产品（不然这个软件只对某一家的资料好使）。
_library_aliases: dict[str, str] = {}


def _normalize(packs) -> frozenset[str]:
    out = {p for p in packs if p in PACKS}
    out.add(GENERAL)
    return frozenset(out)


def active_packs() -> frozenset[str]:
    global _active
    if _active is not None:
        return _active
    raw = os.environ.get("DOMAIN_PACKS", "auto").strip().lower()
    if raw and raw != "auto":
        _active = _normalize(p.strip() for p in raw.split(",") if p.strip())
    else:
        # 还没看过库，先按通用跑；Retriever 刷新索引时会调 apply_autodetect
        _active = frozenset({GENERAL})
    return _active


def set_active(packs) -> frozenset[str]:
    global _active
    _active = _normalize(packs)
    return _active


def reset() -> None:
    """回到"还没识别"的状态（测试、切换知识库时用）。"""
    global _active
    _active = None


def env_is_auto() -> bool:
    raw = os.environ.get("DOMAIN_PACKS", "auto").strip().lower()
    return not raw or raw == "auto"


# 这些词每个行业都会写，不能当"行业证据"；只用于章节意图，不参与行业判定。
# 依据：拿通用词投票时，一份药品销售 PPT 靠"产品"就能给 AI 包投票，
# 一份 AI 方案靠"生产"就能给工业包投票，最后每个包都被拉起来，等于没识别。
_DETECT_STOP: frozenset[str] = frozenset({
    "产品", "系统", "数据", "分析", "报告", "方案", "服务", "平台", "管理",
    "客户", "团队", "项目", "业务", "内容", "功能", "流程", "制度", "标准",
    "规范", "要求", "质量", "安全", "成本", "价格", "时间", "人员", "工作",
    "使用", "操作", "需求", "设计", "开发", "测试", "版本", "规划", "推广",
    "销售", "市场", "培训", "医学", "内部", "综合", "应用", "维护",
})


def _hit_terms(text_blob: str, terms: tuple[str, ...]) -> set[str]:
    """命中了哪些词，每个词只算一次。

    不按出现次数算：同一段话把"患者"写十遍，只能说明它常提患者，
    不能说明它更属于医药。按次数计分，长文档和口头禅会把分数刷上去，
    识别就失真了。
    """
    return {t for t in terms if t and t in text_blob}


def _evidence(
    names: list[str],
    texts: list[str],
    tags: list[str] | tuple[str, ...] = (),
) -> dict[str, tuple[set[str], set[str], set[str]]]:
    """逐包统计"命中了几个不同的词"，分三路：文件名 / 标签 / 正文。

    通用词不算证据：「产品」「系统」「数据」「报告」每个行业都写，
    拿它们投票必然把不相干的包也拉起来（实测：一份药品销售 PPT 里的
    "产品" 会给 AI 包投票）。这些词留在各包的章节意图里仍有用，
    只是不参与"这是哪个行业"的判断。
    """
    name_blob = "\n".join(names).lower()
    text_blob = "\n".join(texts).lower()
    tag_blob = "\n".join(tags).lower()
    out: dict[str, tuple[set[str], set[str], set[str]]] = {}
    for key, pack in PACKS.items():
        terms = tuple(t.lower() for t in pack.detect if t not in _DETECT_STOP)
        out[key] = (
            _hit_terms(name_blob, terms),
            _hit_terms(tag_blob, terms),
            _hit_terms(text_blob, terms),
        )
    return out


def score_packs(
    names: list[str], texts: list[str], tags: list[str] | tuple[str, ...] = ()
) -> dict[str, int]:
    """给每个行业包打分：文件名 3 分/词，标签 2 分/词，正文 1 分/词。

    同一份材料里同一个词只算一次（见 _hit_terms），出现十遍不涨分。
    """
    scores: dict[str, int] = {}
    for key, (n, t, b) in _evidence(names, texts, tags).items():
        scores[key] = 3 * len(n) + 2 * len(t) + len(b)
    return scores


def classify_doc(
    name: str,
    text: str = "",
    tags: list[str] | tuple[str, ...] = (),
) -> tuple[list[str], dict[str, int]]:
    """给单份资料定行业。返回 (行业包列表, 各包得分)。

    判错了比不判更糟，所以条件卡得紧，满足其一才算：
    - 文件名/标签点到这个行业，且全篇不同的行业词 ≥2（名字已经说明它是什么）；
    - 全篇不同的行业词 ≥3（名字没点明，但内容够集中）。

    只看"不同词"：同一个词在文件名、标签、正文各出现一次，仍然只算一个词。
    只命中一个词（"患者""设备""维护"）不判——这种词跨行业太常见。
    一份资料可以同时属于两个行业（比如"AI 医疗方案"），不冲突。
    """
    evidence = _evidence([name], [text], tags)
    scores: dict[str, int] = {}
    picked: list[str] = []
    for key, (n, t, b) in evidence.items():
        scores[key] = 3 * len(n) + 2 * len(t) + len(b)
        named = len(n | t)
        total = len(n | t | b)
        if (named >= 1 and total >= 2) or total >= 3:
            picked.append(key)
    picked.sort(key=lambda k: -scores.get(k, 0))
    return picked, scores


def autodetect(
    names: list[str],
    texts: list[str],
    tags: list[str] | tuple[str, ...] = (),
) -> frozenset[str]:
    """按整个库判断"该开哪些行业包"——数有几份资料投了票，不看总分。

    为什么不用总分：11 份资料每份只顺带提一个"患者"，加起来也能凑到阈值，
    那不是这个库的行业，只是大家都会说的词。改成按资料投票后：

    - 一份资料投票：名字/标签点到该行业且全篇不同词 ≥2，或全篇不同词 ≥3；
    - 开包条件：≥2 份资料投票，或 1 份资料"名字点到 + 全篇 ≥3 个词"（强证据）；
    - 都不满足就只留通用层。宁可少开一个包，也不给全库乱加词。
    """
    votes: dict[str, int] = {}
    strong: dict[str, int] = {}
    for key, (n, t, b) in _evidence(names, texts, tags).items():
        named = len(n | t)
        total = len(n | t | b)
        if (named >= 1 and total >= 2) or total >= 3:
            votes[key] = votes.get(key, 0) + 1
        if named >= 1 and total >= 3:
            strong[key] = strong.get(key, 0) + 1
    picked = {k for k, v in votes.items() if v >= 2 or strong.get(k, 0) >= 1}
    return _normalize(picked)


def apply_autodetect(names: list[str], texts: list[str]) -> frozenset[str]:
    """环境变量没写死时，按库内容自动装包；返回最终启用集合。"""
    if not env_is_auto():
        return active_packs()
    return set_active(autodetect(names, texts))


def labels(packs: frozenset[str] | None = None) -> list[str]:
    packs = packs if packs is not None else active_packs()
    return [PACKS[p].label for p in sorted(packs) if p in PACKS]


def label_of(key: str) -> str:
    pack = PACKS.get(key or "")
    return pack.label if pack else ""


# ---------------------------------------------------------------- 合并后的词表
@lru_cache(maxsize=32)
def _merged(packs: frozenset[str]) -> dict[str, dict]:
    section = dict(SECTION_INTENT)
    syn = dict(SYNONYMS)
    aliases: dict[str, str] = {}
    structural = dict(STRUCTURAL_FIELDS)
    kinds = dict(DIGEST_KINDS)
    prefixes: tuple[str, ...] = ()
    suffixes: tuple[str, ...] = ()
    out_of_scope: tuple[str, ...] = ()

    for key in sorted(packs):
        pack = PACKS.get(key)
        if not pack:
            continue
        section.update(pack.section_intent)
        syn.update(pack.synonyms)
        aliases.update(pack.topic_aliases)
        structural.update(pack.structural)
        kinds.update(pack.digest_kinds)
        prefixes += pack.name_prefixes
        suffixes += pack.name_suffixes
        out_of_scope += pack.out_of_scope

    aliases.update(_library_aliases)

    return {
        "section": section,
        "synonyms": syn,
        "aliases": aliases,
        "structural": structural,
        "kinds": kinds,
        "prefixes": prefixes,
        "suffixes": suffixes,
        "out_of_scope": out_of_scope,
    }


def section_intent(pack: str | None = None) -> dict[str, tuple[str, ...]]:
    """章节意图词表。

    传包名时只合并"通用 + 这个包"，用于给某一份资料的段落打分——
    医药段落不该因为库里还有 AI 资料就吃到 AI 的章节加成。
    不传则返回当前所有已启用包的并集（兼容旧调用）。
    """
    if pack is None:
        return _merged(active_packs())["section"]
    keys = frozenset({GENERAL, pack}) if pack else frozenset({GENERAL})
    return _merged(keys)["section"]


def synonyms() -> dict[str, tuple[str, ...]]:
    return _merged(active_packs())["synonyms"]


def topic_aliases() -> dict[str, str]:
    return _merged(active_packs())["aliases"]


def structural_fields() -> dict[str, tuple[str, ...]]:
    return _merged(active_packs())["structural"]


def digest_kinds() -> dict[str, tuple[str, ...]]:
    return _merged(active_packs())["kinds"]


def out_of_scope_terms() -> tuple[str, ...]:
    return _merged(active_packs())["out_of_scope"]


def product_noise() -> tuple[tuple[str, ...], tuple[str, ...]]:
    merged = _merged(active_packs())
    return merged["prefixes"], merged["suffixes"]


def noise_for(name: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """按"这份文件的名字像不像药"决定剥哪些修饰词。

    为什么不能只看 product_noise()：入库发生在行业判定**之前**，那时医药包
    还没激活，"枸橼酸示例必利片"剥不掉剂型，主题名就变成了带盐根的长名；
    等刷新索引时包激活了、别名学成了短名，两边对不上，主题过滤整个失效。
    所以只要名字本身像药（name_is_pharma），就补上医药包的盐根/剂型表，
    和何时激活无关——"芯片规格书"不受影响。
    """
    prefixes, suffixes = product_noise()
    if name and name_is_pharma(name):
        prefixes = prefixes + PHARMA_PACK.name_prefixes
        suffixes = suffixes + PHARMA_PACK.name_suffixes
    # 去重但保序，避免同一修饰词剥两次
    prefixes = tuple(dict.fromkeys(prefixes))
    suffixes = tuple(dict.fromkeys(suffixes))
    return prefixes, suffixes


# 文件名里常见的"这份文件是干什么的"字样，不能当成产品名/别名。
_ALIAS_STOP: tuple[str, ...] = (
    "培训", "汇报", "资料", "说明", "手册", "终稿", "初稿", "补充", "修订",
    "方案", "计划", "总结", "内部", "使用", "产品", "市场", "推广", "幻灯",
    "演示", "讲稿", "第", "章", "版", "课件", "笔记", "汇编", "合集",
    # 句子碎片不能当别名：文件名里的"我们在做什么""怎么用"不是产品叫法
    "我们", "你们", "他们", "怎么", "什么", "如何", "为什么", "介绍", "概览",
)


def _strip_product(part: str, prefixes: tuple[str, ...], suffixes: tuple[str, ...]) -> str:
    """把"枸橼酸××片"这类名字剥成核心名"××"。剥完太短就不剥，避免剥成单个字。"""
    core = part
    for p in prefixes:
        if p and core.startswith(p) and len(core) - len(p) >= 2:
            core = core[len(p):]
            break
    for s in sorted(suffixes, key=len, reverse=True):
        if s and core.endswith(s) and len(core) - len(s) >= 2:
            core = core[: -len(s)]
            break
    return core


def learn_aliases(names: list[str]) -> dict[str, str]:
    """从文件名里学"同一个东西的几种叫法"，学到的是别名 → 主名。

    为什么从文件名学：一个库里"××片（××）""××-××"这种写法很常见，
    括号里/横杠后往往就是员工嘴里的商品名。这种东西只有用户的文件知道，
    写死在代码里就等于把这个软件锁死在某一家的产品上。

    规则：
    - 用横杠、下划线、括号等把文件名切开；
    - 第一段能剥出 2~10 个字的"主名"就当主名；
    - 其余段剥完也像名字（不含数字、不含"培训/汇报/资料"这类词）的，记成别名；
    - 学不出来就返回空表，检索照常按原名匹配。

    文件名里学不到的，由 learn_aliases_from_texts 从正文补（商品名/简称）。
    """
    out: dict[str, str] = {}
    for name in names:
        prefixes, suffixes = noise_for(name)
        canon = _canon_from_filename(name, prefixes, suffixes)
        if not canon:
            continue
        base = name.rsplit(".", 1)[0] if "." in name else name
        parts = [
            p.strip()
            for p in re.split(r"[-—_、,，/|（）()【】\[\]\s]+", base)
            if p.strip()
        ]
        for part in parts:
            core = _strip_product(part, prefixes, suffixes)
            if not core or core == canon:
                continue
            if (
                2 <= len(core) <= 10
                and not re.search(r"\d", core)
                and not any(s in part for s in _ALIAS_STOP)
            ):
                out.setdefault(core, canon)
    return {k: v for k, v in out.items() if k != v}


def _canon_from_filename(
    name: str, prefixes: tuple[str, ...] | None = None, suffixes: tuple[str, ...] | None = None
) -> str | None:
    """文件名里的"主名"：第一段能剥出 2~10 个字的像名字的片段。"""
    if prefixes is None or suffixes is None:
        prefixes, suffixes = noise_for(name)
    base = name.rsplit(".", 1)[0] if "." in name else name
    parts = [
        p.strip()
        for p in re.split(r"[-—_、,，/|（）()【】\[\]\s]+", base)
        if p.strip()
    ]
    for part in parts:
        core = _strip_product(part, prefixes, suffixes)
        # 主名要"像名字"：要么剥掉过盐根/剂型，要么本身就短（≤6 字）。
        # 否则"整句标题"（比如带着用途后缀的长文件名）会被当成产品名。
        if core != part or len(part) <= 6:
            if (
                2 <= len(core) <= 12
                and not re.search(r"\d", core)
                and not any(s in part for s in _ALIAS_STOP)
            ):
                return core
    return None


# 正文里的别名线索（只认写法明确的，宁可漏也不猜）：
#   商品名：安胃宁 / 别名：必利   → 别名（必须带冒号，"以下简称"公司"" 这种行文括号不算）
#   通用名称：示例必利片 / 产品名称：示例必利     → 主名锚点
_ALIAS_LABEL = re.compile(
    r"(?:商品名|商品名称|别名|又称|亦称|代号|品牌名|曾用名)\s*[:：]\s*"
    r"([^\s，。；、,;（）()：:\"]{2,10})"
)
_CANON_LABEL = re.compile(
    r"(?:通用名称|通用名|产品名称|产品名|正式名称|标准名称)\s*[:：]\s*"
    r"([^\s，。；、,;（）()：:\"]{2,12})"
)
# 「甲公司（以下简称"公司"）」这种括号是行文习惯，不是别名
_BRACKET_NOISE = re.compile(r"简称|下称|或称|又称|即|如|例如|比如|或者|或者|等$|等")


# 名字里不该出现的行文虚词/指代词：一出现就说明抓到的是句子碎片，不是名字
_NAME_BAD_CHARS = re.compile(r"[的了是在和与或及本该其这那又称即为并由我你他它]")

# 这些词是组织/通用叫法，不是产品别名。学到"公司→某产品"会让问"公司年假"
# 的人被当成在问那份产品资料，主题过滤直接跑偏。
_ALIAS_RESERVED: frozenset[str] = frozenset({
    "公司", "集团", "企业", "部门", "中心", "项目", "系统", "平台", "团队",
    "客户", "用户", "业务", "服务", "工厂", "医院", "学校", "协会", "委员会",
    "政府", "机构", "产品", "品牌", "系列", "型号", "规格", "总部", "分公司",
    "子公司", "门店", "银行", "酒店", "机场", "部门", "单位", "组织",
    # 给药途径/剂型/评价词：括号里常出现，但不是"这个东西叫什么"
    "口服", "外用", "注射", "静滴", "冲服", "含服", "吞服", "嚼服", "颗粒",
    "片剂", "胶囊", "注射液", "喷雾", "滴眼", "医保", "基药", "首仿",
    "竞品", "市场", "分析", "格局", "份额", "疗效", "安全", "用法", "用量",
    "适应症", "禁忌", "贮藏", "规格", "有效期",
})

# 别名只能是"名字"：汉字或字母，不能带书名号、注册商标符号、标点
_NAME_ONLY = re.compile(r"^[\u4e00-\u9fffA-Za-z]{2,10}$")


def _looks_like_name(s: str) -> bool:
    """像名字的短词：2~10 字、纯汉字/字母、无数字、不含行文词、不是组织通用词。"""
    return (
        bool(_NAME_ONLY.match(s))
        and not re.search(r"\d", s)
        and not any(w in s for w in _ALIAS_STOP)
        and not _NAME_BAD_CHARS.search(s)
        and s not in _ALIAS_RESERVED
    )


def learn_aliases_from_texts(pairs: list[tuple[str, str]]) -> dict[str, str]:
    """从正文里学别名：**不写死任何具体产品**，只认三种高置信写法。

    1. 标签式：「商品名：安胃宁」「别名：××」→ 学到别名；
       「通用名称：示例必利片」给出主名锚点（文件名是"产品培训手册"时靠它）。
    2. 括号展开：「示例必利片（安胃宁）」「安胃宁（示例必利片）」——
       只在一端等于本资料主名时才认，避免把"功能性消化不良（FD）"这类
       病名缩写当成产品别名。
    3. 行文括号（"以下简称"）一律不认。

    这样换个产品、换个行业，只要资料里写了"商品名/简称"，检索就能听懂
    员工嘴里的叫法；资料没写就按原名匹配，不做任何猜测。
    """
    out: dict[str, str] = {}
    for name, text in pairs:
        prefixes, suffixes = noise_for(name)
        sample = (text or "")[:20000]
        if not sample:
            continue
        canon = _canon_from_filename(name, prefixes, suffixes)
        m = _CANON_LABEL.search(sample)
        if m:
            labeled = _strip_product(m.group(1).strip(), prefixes, suffixes)
            if _looks_like_name(labeled):
                # 正文自己写的通用名称优先：文件名常常只是"培训手册"这种体裁名
                canon = labeled
        if not canon:
            continue

        for m in _ALIAS_LABEL.finditer(sample):
            alias = _strip_product(m.group(1).strip(), prefixes, suffixes)
            if alias and alias != canon and _looks_like_name(alias):
                out.setdefault(alias, canon)

        def _noise_before(pos: int) -> bool:
            return bool(_BRACKET_NOISE.search(sample[max(0, pos - 6):pos]))

        # 全称（简称）：主名（可带剂型/型号修饰）在前
        for m in re.finditer(
            rf"{re.escape(canon)}[\u4e00-\u9fffA-Za-z]{{0,4}}（([^（）()：:，。、]{{2,8}})）",
            sample,
        ):
            if _noise_before(m.start()):
                continue
            alias = m.group(1).strip()
            if alias != canon and _looks_like_name(alias):
                out.setdefault(alias, canon)
        # 简称（全称）：主名在括号里
        for m in re.finditer(
            rf"([^（）()：:，。、\s]{{2,8}})（{re.escape(canon)}[\u4e00-\u9fffA-Za-z]{{0,4}}）",
            sample,
        ):
            if _noise_before(m.start()):
                continue
            alias = m.group(1).strip()
            if alias != canon and _looks_like_name(alias):
                out.setdefault(alias, canon)
    return out


def set_library_aliases(mapping: dict[str, str] | None) -> None:
    """把当前库学到的别名装进词表；换库/删文件时重新调一次即可。"""
    global _library_aliases
    clean = {k: v for k, v in (mapping or {}).items() if k and v and k != v}
    if clean == _library_aliases:
        return
    _library_aliases = clean
    _merged.cache_clear()


# "这个名字本身像不像药"的排除词。芯片/卡片/图片这些词里也有"片"，
# 拿剂型后缀直接切会把"芯片规格书"切成"芯"。
_PHARMA_NAME_STOP: tuple[str, ...] = (
    "芯片", "卡片", "图片", "照片", "名片", "胶片", "切片", "碎片", "照片",
    "颗粒物", "颗粒状", "芯片组", "相片", "底片",
)


def name_is_pharma(name: str) -> bool:
    """只看文件名，判断它是不是一份药品/医疗器械类资料。

    用途只有一个：从文件名里剥"盐根/剂型"这类修饰之前，先确认它真是药。
    库里有医药资料，不代表"芯片规格书"也该被剥成"芯"。

    要分段看："示例立酮片-安胃平"这种「通用名-商品名」写法，剂型"片"在
    第一段里，整串并不以"片"结尾；只看整串会漏判，主题名就带上了"片"，
    和别名表里的短名对不上。
    """
    base = name.rsplit(".", 1)[0] if "." in name else name
    if any(stop in base for stop in _PHARMA_NAME_STOP):
        return False
    parts = [p.strip() for p in re.split(r"[-—_、,，/|（）()【】\[\]\s]+", base) if p.strip()] or [base]
    suffixes = PHARMA_PACK.name_suffixes
    prefixes = PHARMA_PACK.name_prefixes
    for part in parts:
        if any(part.endswith(s) for s in suffixes) and len(part) > 2:
            return True
        if any(part.startswith(p) and len(part) > len(p) for p in prefixes):
            return True
    return any(t in base for t in ("说明书", "片剂", "胶囊", "注射液", "颗粒", "口服液"))
