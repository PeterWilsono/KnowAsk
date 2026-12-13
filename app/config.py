"""应用配置：环境变量 / .env 打底，界面里保存的 data/settings.json 覆盖在上层。

优先级：data/settings.json  >  .env / 环境变量  >  代码默认值

为什么要反过来覆盖：界面是给不碰命令行的人用的。用户在图里粘了 Key，
下一次启动如果被 .env 里的旧值盖掉，他会以为"设置没保存"。所以文件优先。
代码里依旧不写死任何密钥。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

SETTINGS_FILENAME = "settings.json"
# 界面可写、且允许热生效的字段：配置名（JSON 里的键） → 属性名
WRITABLE_FIELDS = {
    "provider": "provider",
    "base_url": "llm_base_url",
    "api_key": "llm_api_key",
    "model": "llm_model",
    "thinking": "thinking",
}


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def app_home() -> Path:
    """程序根目录。

    安装版由启动器设置 KNOWASK_HOME（exe 所在目录），源码运行则用项目根。
    """
    raw = os.environ.get("KNOWASK_HOME", "").strip()
    return Path(raw).resolve() if raw else Path(__file__).resolve().parents[1]


def _default_data_dir() -> Path:
    raw = _env("DATA_DIR")
    if raw:
        return Path(raw)
    # 安装版把「程序数据」摆在安装目录里，用户看得到但不用碰
    return app_home() / ("程序数据" if _env("KNOWASK_HOME") else "data")


def _default_library_dir() -> Path:
    raw = _env("LIBRARY_DIR")
    if raw:
        return Path(raw)
    return app_home() / "知识库"


def _default_convert_dir() -> Path:
    """转格式的成品放在安装目录下的「转格式」，和「知识库」并排。"""
    raw = _env("CONVERT_DIR")
    if raw:
        return Path(raw)
    return app_home() / "转格式"


@dataclass
class Settings:
    # 品牌（只影响显示：页面标题、回答落款、启动器）
    app_name: str = field(default_factory=lambda: _env("APP_NAME", "知问"))
    app_name_en: str = field(default_factory=lambda: _env("APP_NAME_EN", "KnowAsk"))

    # 存储：默认本地 SQLite，改 DATABASE_URL 即可切 MySQL
    # 库文件名保留 medask.db：老用户升级后要能接着读原来的资料库，改名等于丢数据
    # 库文件名保留 medask.db：老用户升级后要能接着读原来的资料库，改名等于丢数据
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", f"sqlite:///{(_default_data_dir() / 'medask.db').as_posix()}"))
    data_dir: Path = field(default_factory=_default_data_dir)
    # 知识库文件夹：用户自己的资料在这里，每个分类一个子目录
    library_dir: Path = field(default_factory=_default_library_dir)
    # 转格式的成品目录：装在哪就在哪，跟着安装位置走，不写死盘符
    convert_dir: Path = field(default_factory=_default_convert_dir)

    # 大模型（OpenAI 兼容接口：方舟 / 硅基流动 / DeepSeek / Ollama 均可）
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL"))
    # 平台标识，只用于界面回显（ark / deepseek / siliconflow …）
    provider: str = field(default_factory=lambda: _env("LLM_PROVIDER"))
    # 思考档位：off 快答 / auto 平衡 / deep 深思
    thinking: str = field(default_factory=lambda: _env("LLM_THINKING", "auto"))

    # 向量模型（可选；不配置则自动退化为 BM25 关键词检索）
    embedding_base_url: str = field(default_factory=lambda: _env("EMBEDDING_BASE_URL"))
    embedding_api_key: str = field(default_factory=lambda: _env("EMBEDDING_API_KEY"))
    embedding_model: str = field(default_factory=lambda: _env("EMBEDDING_MODEL"))

    # 精排模型（可选；不配置则用内置启发式打分）
    rerank_base_url: str = field(default_factory=lambda: _env("RERANK_BASE_URL"))
    rerank_api_key: str = field(default_factory=lambda: _env("RERANK_API_KEY"))
    rerank_model: str = field(default_factory=lambda: _env("RERANK_MODEL", "bge-reranker-v2-m3"))

    # 精排分数低于该值就拒答。用 50 题评测集做网格搜索得到：
    # 0.12 低于所有正常题的最低分（0.17），不会误伤；
    # 注意它能拦的只是"完全无关"的问题，"库里没这个东西但词面重叠"要靠领域包那道闸门。
    refuse_threshold: float = field(default_factory=lambda: float(_env("REFUSE_THRESHOLD", "0.12")))
    # 召回阶段先捞这么多条，再交给精排
    recall_k: int = field(default_factory=lambda: int(_env("RECALL_K", "50")))

    # 两道可选闸门（默认关闭）。它们是给栏目固定的资料（说明书、规格书、合同模板）写的：
    # 1) 问的东西库里完全没有就直接拒；2) 问固定栏目（批准文号/医保/英文名）而
    # 候选段落里没有就拒。通用知识库栏目不固定，开着会误拒，需要时再打开。
    topic_guard: bool = field(default_factory=lambda: _env("TOPIC_GUARD", "0") in {"1", "true", "yes"})
    structural_guard: bool = field(
        default_factory=lambda: _env("STRUCTURAL_GUARD", "0") in {"1", "true", "yes"}
    )

    # 简单访问口令（可选；设置后 /api/* 需带 X-Access-Token）
    access_token: str = field(default_factory=lambda: _env("ACCESS_TOKEN"))

    # 检索与分块参数
    chunk_size: int = field(default_factory=lambda: int(_env("CHUNK_SIZE", "500")))
    chunk_overlap: int = field(default_factory=lambda: int(_env("CHUNK_OVERLAP", "80")))
    # 交给模型几段资料：4 段常常凑不出完整答案，6 段够覆盖一个问题的几个侧面
    top_k: int = field(default_factory=lambda: int(_env("TOP_K", "6")))
    # 参考资料总字数上限：超过就优先给"命中块"而不是整节，避免一条资料吃掉全部预算。
    # 16000 字是为了让 6 条资料都能给"整节"——只给命中块时模型常常只答半截，
    # 缺了前后文就补不出条件、例外和责任方。
    context_budget: int = field(default_factory=lambda: int(_env("CONTEXT_BUDGET", "16000")))
    history_turns: int = field(default_factory=lambda: int(_env("HISTORY_TURNS", "2")))

    # 上传限制。500MB 是"一份带高清大图的 PPT"的量级；
    # 真正的瓶颈从来不是这个数字，而是解析时别把整份文件读进内存（见 ingestion.parse_path）。
    max_upload_mb: int = field(default_factory=lambda: int(_env("MAX_UPLOAD_MB", "500")))
    max_files_per_batch: int = field(default_factory=lambda: int(_env("MAX_FILES_BATCH", "50")))
    # PPT 超过这个大小就走 zip 直抽文字，绕开 python-pptx 的完整对象模型
    pptx_fast_mb: int = field(default_factory=lambda: int(_env("PPTX_FAST_MB", "12")))
    # 纯文本 / CSV 要整份读进内存才能切词和分列，超过这个大小就请用户拆开
    max_text_mb: int = field(default_factory=lambda: int(_env("MAX_TEXT_MB", "80")))

    # 构造时自动把界面里保存过的设置叠上来
    def __post_init__(self) -> None:
        self.load_saved()

    # ---------- 界面设置文件 ----------
    @property
    def settings_path(self) -> Path:
        return self.data_dir / SETTINGS_FILENAME

    def load_saved(self) -> dict:
        path = self.settings_path
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if isinstance(data, dict):
            self.apply(data)
            return data
        return {}

    def apply(self, data: dict) -> None:
        """把一份配置补丁写进当前对象（热更新，不需要重启服务）。"""
        for key, attr in WRITABLE_FIELDS.items():
            if key in data and data[key] is not None:
                setattr(self, attr, str(data[key]).strip())
        if "thinking" in data:
            value = str(data["thinking"]).strip().lower()
            self.thinking = value if value in {"off", "auto", "deep"} else "auto"

    def save(self, patch: dict) -> dict:
        """合并写入 settings.json，并立即应用到内存。返回合并后的完整文件内容。"""
        current: dict = {}
        path = self.settings_path
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    current = loaded
            except (OSError, ValueError):
                current = {}
        for key in WRITABLE_FIELDS:
            if key in patch and patch[key] is not None:
                current[key] = str(patch[key]).strip()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        self.apply(current)
        return current

    def clear_key(self) -> None:
        self.save({"api_key": ""})

    # ---------- 派生状态 ----------
    @property
    def masked_key(self) -> str:
        key = self.llm_api_key
        if not key:
            return ""
        if len(key) <= 8:
            return "•" * len(key)
        return f"{key[:4]}{'•' * 6}{key[-4:]}"

    @property
    def seeds_dir(self) -> Path:
        return self.data_dir / "seeds"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def pptx_fast_bytes(self) -> int:
        return self.pptx_fast_mb * 1024 * 1024

    @property
    def max_text_bytes(self) -> int:
        return self.max_text_mb * 1024 * 1024

    @property
    def upload_tmp_dir(self) -> Path:
        """大文件先落在这里再解析，避免整份读进内存。启动时清空。"""
        return self.data_dir / "上传缓存"

    @property
    def convert_tmp_dir(self) -> Path:
        """待转文件先放这里，转完即删，不留在成品目录里。"""
        path = self.data_dir / "上传缓存" / "转格式"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def mock_llm(self) -> bool:
        """未配置大模型时进入演示模式：不调用外部接口，返回检索摘要。"""
        return not (self.llm_base_url and self.llm_api_key and self.llm_model)

    @property
    def embedding_enabled(self) -> bool:
        base = self.embedding_base_url or self.llm_base_url
        key = self.embedding_api_key or self.llm_api_key
        return bool(base and key and self.embedding_model)

    @property
    def effective_embedding_base(self) -> str:
        return (self.embedding_base_url or self.llm_base_url).rstrip("/")

    @property
    def effective_embedding_key(self) -> str:
        return self.embedding_api_key or self.llm_api_key
