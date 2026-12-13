# 参与开发（Contributing）

## 本地跑起来

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements.txt
pip install pytest
copy .env.example .env        # 填自己的 Key；不填也能跑，进"演示模式"
python run.py                 # 或双击 启动知问.bat
```

打开 `http://127.0.0.1:8000`。跑测试：

```bash
pytest -q
```

## 提交前请自查

1. `pytest -q` 全绿（当前 146 条）。
2. `python scripts/check_secrets.py` 输出"没发现 Key、个人路径、内网地址"（有问题直接退出码 1，可以挂成 pre-commit）。
3. 没有把 `data/`、`知识库/`、`.env`、`settings.json` 加进提交：`git status` 看一眼。
4. 没有硬编码 Key、内网地址、个人路径（`C:\Users\你的名字`）。
5. 改版本号的话，五处要一起改：`app/version.py`、`launcher.py`、`app/static/app.js`、`index.html`、`installer/knowask.iss`，`tests/test_version.py` 会盯。
6. 动了依赖就顺手更新 `requirements.lock`（见文件头注释里的两条命令）。

## 代码风格

- 后端 Python 3.11，函数短、注释写"为什么"而不是"做了什么"。
- 前端原生 JS，不引框架；新控件优先复用 `UiPop`、现有 CSS 变量。
- 中文文案统一用"你"，不用"您"。

## 提交信息

`fix: 覆盖安装后仍是旧版` / `feat: 解读页支持上下滚动` / `docs: 补安装说明`，一句话说清改了什么。
