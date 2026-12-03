# S0 — 端到端最小切片（vertical slice）

> 共享数据模型、接口契约、工程约定见 `00-overview.md`。本文件只描述 S0 范围。
> 目标：用最少代码把链路从头打通到尾、**跑得起来**，先不接真实投递、不接持久化。

---

## 背景

这是整个项目的第一块骨架。完成后应能在本地一条命令跑完「拉 → 滤 → 抽 → 打印」，验证 LangGraph 图、RSS 解析、关键词过滤、DeepSeek 抽取四块各自能工作并串通。投递与去重故意推迟到 S1/S2。

## 范围（做什么）

1. **项目骨架**：`pyproject.toml`、`src/digest/` 包、`config/settings.py`、`.env.example`、`main.py`。依赖：`langgraph`、`langchain`、`langchain-deepseek`、`feedparser`（或 `httpx`+XML）、`pydantic`、`pyyaml`、`python-dotenv`。
2. **schemas.py**：落 `Paper`、`PaperSummary`（见 00 §4）。
3. **sources.py**：`PaperSource` 抽象 + `RssDailySource`。
   - 拉**单一分类**（如 `cs.AI`）的 RSS/Atom feed。endpoint 以 `info.arxiv.org/help/rss.html` 为准核对（当前形如 `https://rss.arxiv.org/rss/<category>`）。
   - 解析出 `Paper` 列表；`arxiv_id` 去版本号规范化；`announced_date` 取自 feed。
   - 带自定义 User-Agent；多分类时请求间隔 ≥3 秒（S0 单分类可暂不触发限速，但接口要预留）。
4. **filters.py**：纯函数关键词过滤。
   - 输入 `list[Paper]` + 关键词集合，输出命中子集。
   - 大小写不敏感、词边界处理（避免 "RL" 误命中 "world"）。在 title+abstract 上匹配。
   - 先实现最简单的「命中任一关键词即保留」+ top-N 截断。
5. **summarizer.py**：DeepSeek 逐篇抽取（**串行**）。
   - 输入单篇 `Paper.abstract`，structured output 约束为 `PaperSummary`，`core_contribution` 为 1–3 句**中文**。
   - LLM 实例从 `settings.py` 注入；带 `thinking disabled`。
6. **graph.py / state.py / nodes.py**：LangGraph 线性图。
   - 节点：`fetch_papers → filter_papers → summarize_papers → assemble_report`。
   - S0 的 `assemble_report` 只拼一份简单 markdown 并 **print 到 stdout**（不投递、不落地、暂不做空结果条件边）。
   - `main.py` 构图、compile、run 一次。
7. **config**：`categories.yaml`（先填单分类）、`keywords.yaml`（用 PRD §3.2 种子列出一版三组关键词）。

## 锁定决策

- 逐篇抽取**串行循环**，不上并行 fan-out。
- 数据源只接 RSS，单分类。
- 不接邮件/微信，不接 JSONL 持久化，不做去重。
- 输出仅打印到 stdout。

## 实施提示

- DeepSeek structured output 若不稳，退化为「prompt 要求返回 JSON + Pydantic 校验」亦可，但优先用 `with_structured_output`。
- RSS 解析建议同时验证 Atom 与 RSS 两种 endpoint 的字段差异。
- 关键词过滤写成不依赖任何网络/LLM 的纯函数，为 S0 即可加 `tests/test_filters.py` 起步。

## 验收清单

- [ ] 一条命令（`python main.py`）跑完不报错，stdout 打印出当日某单分类的若干篇核心贡献。
- [ ] 拉取数量与 `arxiv.org/list/<cat>/new` 大致对得上。
- [ ] 过滤后保留的论文确为关键词相关；无关论文被剔除（人工抽查当天数据）。
- [ ] 每篇输出 1–3 句中文核心贡献，与 abstract 相符、无明显幻觉。
- [ ] `RssDailySource` 与 `Notifier`/`PaperSource` 抽象就位（即便 S0 只用到 source）。
- [ ] `test_filters.py` 至少覆盖：命中、不命中、词边界、大小写、top-N 截断。

## 产出 / 交接

可运行的 stdout 版日报骨架 + 过滤单测。S1 在此基础上接真实投递。
