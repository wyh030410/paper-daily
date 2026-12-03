# paper_daily

> **个人版说明**：本仓库改自 [YoungZ2357/paper-daily](https://github.com/YoungZ2357/paper-daily)（MIT 许可，原作者版权声明保留在 `LICENSE`）。相对原版的改动：
>
> - **LLM 可换**：支持任意 OpenAI 兼容端点（如自建中转站），在 `.env` 里填 `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`；不填则仍用 DeepSeek。
> - **Python 3.13 可用**：去掉了 `<3.13` 的版本上限。
> - **默认方向改为 AI agent**：`config/keywords.yaml` 重写为 agent / coding agent / harness / agent 评测四组，harness 与评测权重最高；`config/categories.yaml` 收窄到 cs.AI、cs.CL、cs.LG、cs.MA、cs.SE。
> - **关键词兼容复数**：`agent` 现在也能匹配 `agents`（原版不能）。
> - **`config/onboarding.yaml`**：个人订阅模板，支持 `sort_by`；改掉邮箱后运行 `scripts/add_users.py` 即可生成用户。
>
> 快速开始：复制 `.env.example` 为 `.env` 并填写 → 改 `config/onboarding.yaml` 里的邮箱 → `python scripts/add_users.py` → `python main.py`。

每日 arXiv 论文日报 Agent —— 抓取当日新文，筛出 agent / RL / harness 方向，LLM 抽取核心贡献，汇编为日报并投递。

详细设计见 `local/prd.md`，分阶段任务见 `tasks/`。当前进度：**S5 个性化日报**（千人千面：每个用户按自己的关键词 + 长度档位收日报，抓取与抽取仍全局共享一次）。

## 环境

- Python 3.11 及以上（原版固定 3.12；个人版已在 3.13 上跑通测试）
- 依赖通过 `pyproject.toml` 管理

```powershell
# 创建虚拟环境（用 conda base 的 python 3.12）
conda run -n base python -m venv .venv

# 安装依赖
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

## 配置

- `config/categories.yaml` —— 全局**默认**订阅分类（用户未自定义时回退）
- `config/keywords.yaml` —— 全局**默认**关键词集合（用户未自定义时回退）
- `data/users.jsonl` —— **per-user 配置**（S5）：每行一个用户 `{user_id, email, ilink_user_id, keywords, categories, length, status}`。`keywords` 空 / `categories` 为 null 时回退上面的全局模板。`length` ∈ `brief`/`standard`/`comprehensive`（默认篇数 5/15/40，见 `config/settings.py`）。
- `config/recipients.yaml` —— **已退役**，仅作迁移源（见下）
- `.env` —— 凭据，从 `.env.example` 复制：

```powershell
copy .env.example .env
# 至少填入 DEEPSEEK_API_KEY
```

投递渠道按配置自动启用，缺省则跳过该渠道（S5 起改为 **per-user 单收件人**）：

- **邮件**：填 `SMTP_HOST` / `SMTP_FROM`（及 `SMTP_USER`/`SMTP_PASSWORD`）。收件人取自每个用户的 `email`（一人一封）。端口 465 走隐式 TLS，其余（如 587）走 STARTTLS。
- **微信 ilink**：填 `CLAWBOT_API_URL`。推送目标取自每个用户的 `ilink_user_id`。正文发纯文本精简版，并附带完整 markdown 报告文件。
- `CLAWBOT_TO_USER_ID` 等全局渠道凭据仅决定渠道是否启用；具体收件地址来自用户档案。

### 从 recipients.yaml 迁移到 per-user

```powershell
.venv\Scripts\python.exe scripts/migrate_recipients_to_users.py
```

把 `config/recipients.yaml` 的每个邮箱迁成一个用户（`user_id` = 邮箱派生 slug，关键词/分类留空回退全局，档位默认 `standard`），并把现有全局 `data/seen.jsonl` 继承复制给每个用户（首次个性化跑批不重发旧文）。脚本幂等，可重复跑。之后直接编辑 `data/users.jsonl` 维护用户即可，无需改代码。

## 运行

```powershell
.venv\Scripts\python.exe main.py            # 用本地日期
.venv\Scripts\python.exe main.py 2026-06-15 # 指定 arXiv 公告日
```

行为（S5 per-user fan-out）：载入活跃用户 → 抓取**所有用户分类的并集**当日 RSS（一次，礼貌爬取）→ 各用户按**自己的 seen** 去重、按**自己的关键词 + 长度档位**过滤 → 对所有用户选中论文的**并集只 LLM 抽取一次**（跨用户共享缓存）→ 各用户按自己的篇数汇编 → 投递到各自渠道（单用户、单渠道失败均隔离，不拖垮其他人）→ 各用户独立落地 seen / 归档。

## 测试

```powershell
.venv\Scripts\python.exe -m pytest -q
```

- `tests/test_filters.py` —— 关键词过滤纯函数（命中/词边界/大小写/top-N）
- `tests/test_sources.py` —— feed 解析（本地样例 XML，不打网络）
- `tests/test_notifiers.py` —— SMTP / ilink 投递（mock smtplib 与 clawbot，不打网络）
- `tests/test_users.py` —— UserStore 读 active / 原子重写 / 坏行容错 / upsert
- `tests/test_graph.py` —— per-user 端到端：内容差异、档位篇数、跨用户只抽一次、单用户/单渠道失败隔离、空结果策略

## 部署（VPS，无人值守每日运行）

部署方式 = **git 拉代码 + cron 定时唤起一次性脚本**：cron 每天定点调 `deploy/run.sh`，脚本激活 venv 跑一次 `main.py`，跑完即退、日志按日落地。凭据走 VPS 本地 `.env`（不入库），改配置（关键词/分类/名单）`git pull` 即生效，无需改代码。

### 首次部署

```bash
# 1) 拉代码
git clone <repo-url> paper-daily && cd paper-daily

# 2) 建虚拟环境 + 装依赖（Linux 下解释器在 .venv/bin/python）
python3 -m venv .venv
.venv/bin/python -m pip install -e .

# 3) 放真实凭据并收紧权限（.env 不入库）
cp .env.example .env
vim .env                # 至少填 DEEPSEEK_API_KEY；按需填 SMTP / CLAWBOT
chmod 600 .env

# 4) 让入口脚本可执行
chmod +x deploy/run.sh

# 5) 首次先手动跑一次，验证全链路（拉取→投递→落地）
deploy/run.sh                       # 用当天作为 arXiv 公告日
#   日志写到 logs/paper-daily-<UTC日期>.log，逐步可定位
```

### 开启定时

```bash
# 编辑 deploy/crontab.example 里的项目路径，再安装
crontab deploy/crontab.example
crontab -l                          # 确认已生效
```

触发时刻已在 `deploy/crontab.example` 中用 **UTC** 表达并附换算：arXiv 美东午夜更新 = 04:00 UTC（夏令时）/ 05:00 UTC（冬令时），留缓冲后定在 **06:00 UTC**，规避夏令时漂移。需要的话该文件底部附了等价的 systemd timer 配置。

### 更新与运维

`main` 更新后，登上 VPS 进入项目目录拉代码即可；digest 是一次性 cron，`git pull` 后**下次定时触发自动用新代码**，无需重启任何进程：

```bash
git pull                            # 更新代码（配置/名单同步生效）
deploy/run.sh 2026-06-15            # 手动补跑指定 arXiv 公告日
tail -f logs/paper-daily-$(date -u +%F).log   # 看当天日志
```

按「这次改了什么」决定额外动作：

```bash
# 1) 依赖变了（pyproject.toml 增删了包）才需重装；editable 安装下纯代码改动 git pull 即生效
.venv/bin/python -m pip install -e .          # 启用 web 偏好中心则用 -e '.[web]'

# 2) 改动涉及 web 偏好中心（常驻 uvicorn 服务，生产无 --reload）才需重启；不影响 digest cron
sudo systemctl restart paper-daily-web.service
```

> 偏好模型新增带默认值的字段（如 `sort_by`）向后兼容：Pydantic 加载旧 `data/users.jsonl` 中缺该字段的行会自动补默认，**无需数据迁移**。

### 排错

- **没收到日报**：先看当天日志 `logs/paper-daily-<UTC日期>.log`。日志含每步 INFO，末尾有 `run end ... exit=N`，`exit=0` 即正常。
- **单渠道 / 单用户失败**：dispatch 节点按用户、按渠道隔离——某渠道抛错不影响另一渠道，某用户出错不拖垮其他用户；全渠道失败的用户其 seen **不标记**（次日可重投）。状态记在日志的 per-user `delivery_status`。
- **顶层崩溃**：`main.py` 顶层捕获异常并打完整堆栈到日志、以非零码退出，**不影响次日触发**。
- **`python interpreter not found`**：venv 路径不对，重建 `.venv` 或设环境变量 `PAPER_DAILY_PYTHON` 指向解释器。
- **抓取时序不对（漏抓/重抓）**：确认 cron 在 06:00 UTC 之后触发，且「当日」锚定 arXiv 公告日（feed 内容），非 VPS 本地日历日。

## 路线图

| 阶段 | 状态 | 内容 |
| --- | --- | --- |
| S0 | ✅ 已完成 | 端到端最小切片，打印 stdout |
| S1 | ✅ 已完成 | 接 SMTP + ClawBot ilink 投递（渠道隔离） |
| S2 | ✅ 已完成 | 多分类 + 去重 + JSONL 落地 |
| S3 | ✅ 已完成 | VPS cron 部署、时区校准、日志、.env 落位 |
| S4 | 待做 | 过滤调优、并行抽取等优化 |
| S5 | ✅ 已完成 | 个性化日报：per-user 关键词 + 长度档位、UserStore、抽取去重共享 |
