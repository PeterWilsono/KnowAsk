import os
import shutil
from pathlib import Path

# 测试样例是药品说明书，所以要在导入 app 之前把药类领域包打开；
# 产品默认只装通用包（见 app/services/domains.py），这里不影响发布行为。
os.environ.setdefault("DOMAIN_PACKS", "general,pharma")

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

PROJECT_DATA = Path(__file__).parent.parent / "data"
# 医药语料已从发布包里移出（通用版不带领域数据），测试夹具单独放在这里
FIXTURE_SEEDS = Path(__file__).parent / "fixtures" / "seeds"


@pytest.fixture()
def settings(tmp_path):
    # data_dir 必须是临时目录：否则「保存设置」会写进用户真实的 data/settings.json，
    # 也会把用户已经粘好的 Key 带进测试（然后真的去调外网）。
    data_dir = tmp_path / "data"
    if FIXTURE_SEEDS.exists():
        shutil.copytree(FIXTURE_SEEDS, data_dir / "seeds")
    else:
        (data_dir / "seeds").mkdir(parents=True)
    return Settings(
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        data_dir=data_dir,
        library_dir=tmp_path / "知识库",
        llm_base_url="",
        llm_api_key="",
        llm_model="",
        embedding_base_url="",
        embedding_api_key="",
        embedding_model="",
        access_token="",
    )


@pytest.fixture()
def app(settings):
    return create_app(settings)


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c


def parse_sse(body: str) -> list[dict]:
    import json

    events = []
    for block in body.split("\n\n"):
        block = block.strip()
        if block.startswith("data:"):
            events.append(json.loads(block[5:]))
    return events
