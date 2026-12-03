# paper_daily — 任务总览与共享规格

> 本文件是所有里程碑任务（S0–S4）的共享基底：锁定决策、数据模型、接口契约、配置布局、工程约定。
> 各里程碑文件只描述「该阶段做什么」，凡涉及数据结构/接口/配置一律回引本文件，避免重复。
> 详细需求背景见 `local/prd.md`。

---

## 1. 一句话定位

部署在 VPS、每日定时运行的**论文日报 Agent**：从 arXiv RSS 抓当日新文 → 关键词过滤出 agent/RL/harness 方向 → LLM 逐篇抽核心贡献 → 汇编日报 → 经 SMTP 邮件 + 微信 ClawBot ilink 投递。本质是线性批处理 ETL，用 LangGraph 编排（为后续 map-reduce 并行抽取留空间）。

工程首要目标：**尽快可用**。先打通最小端到端切片（S0），上线后再优化（S4）。

---

## 2. 锁定决策（已拍板，实施时不再询问）

| 项 | 决策 |
| --- | --- |
| 任务交付节奏 | 按里程碑 S0–S4，每阶段一份任务简报，plan-first 再执行 |
| 编排框架 | LangGraph + LangChain；MVP 为线性图，逐篇抽取**串行** |
| LLM | **DeepSeek**（`langchain-deepseek`）。沿用 `extra_body={"thinking":{"type":"disabled"}}` 规避 `reasoning_content` 触发 400 |
| 数据源（当日） | arXiv **RSS/Atom feed**（按分类），不用 search API 当主源（见 PRD §4.2） |
| 邮件通道 | **裸 SMTP**（Gmail App Password 或自有域名）；仍封装为 `EmailNotifier` 抽象，便于日后换通道 |
| 微信通道 | ClawBot ilink，输入契约 = **纯文本 + 可选文件附件**（精简纯文本正文 + 附完整 markdown/HTML 文件） |
| 持久化 | **JSONL**（MVP）：① seen-id 去重集合 ② 每日核心贡献归档。不存 PDF/全文/向量库 |
| 抽取输入 | **仅 abstract**，不下载 PDF |
| 输出语言 | **中文**（核心贡献描述与日报正文） |
| 配置外置 | 关键词 / 分类 / 收件名单 / SMTP / ilink 凭据全部走配置或 .env，不硬编码 |

---

## 3. 仍为「可配置默认值」的项（写进配置文件，给默认值，不阻塞实施）

| 项 | MVP 默认值 | 配置位置 |
| --- | --- | --- |
| 订阅分类 | `cs.AI` `cs.LG` `cs.CL` `cs.MA` `cs.SE`（占位，可改） | `config/categories.yaml` |
| 关键词清单 | 用 PRD §3.2 种子列表落一版 yaml | `config/keywords.yaml` |
| 收件名单 | 仅本人邮箱（S1 用） | `config/recipients.yaml` |
| 当日处理上限 N | `30`，按相关性得分降序、同分按 feed 顺序截断 | settings / yaml |
| 空结果日策略 | 默认**发占位日报**「今日无相关更新」；配置开关可切「静默跳过」 | settings |
| 投递时刻 / VPS 时区 | S3 校准，锚定 arXiv 美东午夜更新**之后** | `deploy/crontab.example` |
| 项目代号 | `paper_daily` | — |

---

## 4. 共享数据模型（Pydantic，落于 `src/digest/schemas.py`）

```python
class Paper(BaseModel):
    arxiv_id: str            # 规范化（去版本号 vN，作为去重键）
    title: str
    authors: list[str]
    abstract: str
    link: str
    categories: list[str]
    announced_date: str      # arXiv 公告日（YYYY-MM-DD），非本地日历日

class PaperSummary(BaseModel):
    arxiv_id: str
    title: str
    link: str
    categories: list[str]
    core_contribution: str   # 1–3 句中文核心贡献
```

LangGraph State（`src/digest/state.py`）：

```python
class DigestState(TypedDict):
    run_date: str                    # 锚定 arXiv 公告日
    raw_candidates: list[Paper]      # fetch 产出
    filtered_papers: list[Paper]     # dedup + filter 产出
    summaries: list[PaperSummary]    # summarize 产出
    report_markdown: str
    report_plaintext: str
    delivery_status: dict            # {"email": "ok"/"err:...", "ilink": "ok"/"err:..."}
```

各阶段输出**分通道存放**，不互相覆盖，便于调试与重试。

### 4.1 个性化数据模型（S5 引入，S5/S6 共用）

从「全局广播」转向「per-user」后，用户偏好升级为结构化档案（落于 `src/digest/schemas.py`，存储为 §6 的 `data/users.jsonl`，原子重写）：

```python
class LengthTier(str, Enum):        # 日报长度偏好 → top_n（映射写在配置，可调）
    brief = "brief"                 # 简：少而精
    standard = "standard"           # 标：默认
    comprehensive = "comprehensive" # 详：多而广

class UserProfile(BaseModel):
    user_id: str                    # 稳定主键（slug/uuid）
    email: str | None = None        # 邮件渠道地址
    ilink_user_id: str | None = None  # 微信渠道
    keywords: list[str] = []        # 自定义关键词（空 => 回退全局 keywords.yaml）
    categories: list[str] | None = None  # 可选；None => 回退全局 categories.yaml
    length: LengthTier = LengthTier.standard
    status: str = "active"          # "active" | "unsubscribed"
    created_date: str
    updated_date: str
```

- 全局 `keywords.yaml` / `categories.yaml` 降级为**默认模板**：用户未自定义时回退，"改配置即生效"对默认值仍成立。
- `recipients.yaml`（纯邮箱列表）被用户档案取代；迁移时由它 + 全局关键词种子出一版 `users.jsonl`。
- `UserStore`（`data/users.jsonl`）以**原子重写 + advisory 文件锁**保证跨进程安全：日报 cron 与 S6 的常驻 Web 偏好中心**并发读写**此文件（见 S6）。
- 身份不存 `token` 字段：S6 用**无状态签名令牌**（服务端 secret 签 `user_id`）做自助页身份，无需 per-user 存储。

per-user 管线形态（S5 详述）——**抓取与抽取全局共享、过滤与组装 per-user**，成本不随用户数线性膨胀：

```
fetch(所有用户分类并集，一次) → 各用户: dedup(user seen) + filter(user keywords, tier→top_n)
  → 选中并集只 summarize 一次（共享摘要池） → 各用户: assemble(自己的长度) → deliver(自己的渠道) → persist(user seen / 归档)
```

`seen-id` 去重**降为 per-user**（全局 seen 会让一篇命中挡掉其他用户）。

### 4.2 偏好变更契约（S6 引入，为未来交互 Agent 预留接缝）

入站意图统一收敛为一个类型，由共享的 `PreferenceStore.apply` 消费——**解析意图渠道相关，应用意图共享**：

```python
class PreferenceCommand(BaseModel):
    user_id: str
    action: str         # unsubscribe | resubscribe | set_keywords | set_length | show_settings | unknown
    keywords: list[str] | None = None
    length: LengthTier | None = None
```

S6 入站现为**用户自助 Web 偏好中心**：邮件 footer 的**每用户令牌链接** → 表单提交结构化变更 → 由共享的 `PreferenceStore.apply` 落盘（浏览器当场回显，**无确认邮件**）。`apply` 是渠道无关的共享核心；未来若加对话式 Agent / 其它前端，复用同一 `apply`。

---

## 5. 共享接口契约（Strategy / Notifier 抽象）

```python
class PaperSource(ABC):
    @abstractmethod
    def fetch(self, categories: list[str], run_date: str) -> list[Paper]: ...
# 实现：RssDailySource（默认）、ApiSearchSource（备用，S4 按需）

class Notifier(ABC):
    @abstractmethod
    def send(self, *, subject: str, markdown: str, plaintext: str,
             attachment_path: str | None = None) -> None: ...
# 实现：EmailNotifier（SMTP）、IlinkNotifier（ClawBot）
```

- `IlinkNotifier`：正文发 `plaintext` 精简版，`attachment_path` 非空时附带完整 markdown/HTML 文件（契约 = 纯文本 + 可选文件）。封装 `wechat_clawbot` 的 `send_message`（参考 `local/clawbot-sample.py` 的 `SendMessageReq`/`MessageItem`/`TextItem` 用法）。
- 投递失败**逐渠道隔离**：一个渠道抛错不阻塞另一渠道，结果写入 `delivery_status`。

---

## 6. 目标项目结构（PRD §6，实施以此为准）

```
paper-daily/
├── main.py                 # 入口：构图、compile、run 一次
├── src/digest/
│   ├── graph.py            # 组图、compile、暴露 run()
│   ├── state.py            # DigestState
│   ├── nodes.py            # fetch/dedup/filter/summarize/assemble/deliver/persist
│   ├── edges.py            # 空结果等条件路由
│   ├── sources.py          # PaperSource + RssDailySource / ApiSearchSource
│   ├── filters.py          # 纯函数关键词过滤（可单测）
│   ├── summarizer.py       # LLM 核心贡献抽取
│   ├── notifiers.py        # Notifier + EmailNotifier / IlinkNotifier
│   ├── store.py            # seen-id + 核心贡献归档（JSONL）
│   └── schemas.py          # Paper / PaperSummary / 配置模型
├── config/
│   ├── settings.py         # env、LLM 工厂、SMTP/ilink 注入
│   ├── keywords.yaml
│   ├── categories.yaml
│   └── recipients.yaml
├── tests/
│   ├── test_filters.py
│   ├── test_sources.py     # 本地样例 XML，不打网络
│   └── test_graph.py       # mock LLM/网络
├── deploy/
│   ├── crontab.example
│   └── run.sh
├── .env.example
├── pyproject.toml
└── README.md
```

---

## 7. 工程约定（全程适用）

- **礼貌爬取**：arXiv 请求间隔 ≥3 秒、带自定义 User-Agent；逐分类拉取限速。
- **时序锚定**：「当日」按 arXiv 公告日（feed 内容），不按 VPS 本地日历日。
- **纯函数解耦**：过滤、解析等纯函数与图运行时解耦，可独立单测、不打真实网络。
- **依赖注入**：LLM 实例、SMTP、ilink 凭据经 `config/settings.py` 注入；图逻辑不直接读 env。
- **可测性**：换 LLM / 邮件通道不改图逻辑；过滤与 feed 解析有单测。
- 进程**跑完即退**，无残留；日志可定位每一步。

---

## 8. 里程碑索引

| 文件 | 阶段 | 产出 |
| --- | --- | --- |
| `01-S0-vertical-slice.md` | 端到端最小切片 | 单分类 RSS → 关键词过滤 → 串行抽 1–3 篇 → 打印 stdout |
| `02-S1-delivery.md` | 投递接通 | 接 SMTP + ilink，发给本人邮箱 + 微信 |
| `03-S2-multicat-dedup-persist.md` | 多分类+去重+落地 | 全分类、seen-id 去重、贡献归档，可日常用 |
| `04-S3-vps-deploy.md` | VPS 部署 | cron/systemd、时区校准、日志、.env 落位 |
| `05-S4-optimization.md` | 上线后优化 | 过滤调优、并行 fan-out、空结果打磨、防垃圾箱 |
| `06-S5-personalized-digest.md` | 个性化日报 | per-user 关键词 + 长度档位，抓取/抽取共享、过滤/组装 per-user |
| `07-S6-self-service-lifecycle.md` | Web 偏好中心 | 邮件 footer 令牌链接 → VPS 自助偏好/退订页；实时写档案、无确认邮件；apply 共享核心 |

> S0–S3 = 「尽快可用」目标；S4 上线后迭代；S5–S6 = 个性化与自助（独立特性线，非纯优化）。每阶段独立交付，plan-first。
