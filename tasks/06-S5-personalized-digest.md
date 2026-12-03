# S5 — 个性化日报（per-user 关键词 + 长度档位）

> 共享规格见 `00-overview.md`（§4.1 个性化数据模型）。前置：S3 已无人值守运行；S4 各优化项不阻塞本阶段。
> 目标：从「全局一份广播」升级为「千人千面」——每个用户按**自己的关键词**检索、按**自己的长度档位**收到各自的日报。抓取与 LLM 抽取仍**全局共享一次**，成本不随用户数线性膨胀。

---

## 背景

现状是全局广播：一套全局 `keywords` / `categories` / `top_n`，跑出**一份**日报，`To:` 一次性发给所有 recipients，`seen-id` 去重是**全局**的。这与"不同用户兴趣不同、长度期望不同"直接冲突——本阶段把过滤与组装降到 per-user，同时守住抓取/抽取的共享与礼貌爬取。

最大的设计陷阱有两个：① **抽取成本**——若 per-user 重抽，LLM 调用随用户数爆炸，必须对"选中论文并集"只 summarize 一次；② **全局 seen**——同一篇论文可能对多个用户相关，全局"见过即跳过"会让一个用户的命中永久挡掉其他用户，`seen` 必须降为 per-user。

## 范围（做什么）

1. **数据模型 + 存储**（见 §4.1）：
   - `UserProfile` / `LengthTier` 落 `schemas.py`。
   - `UserStore`（`data/users.jsonl`）：加载全部、内存改、**原子重写**（写临时文件 + rename）+ **advisory 文件锁**，读 active 用户。文件锁是为 S6：日报 cron 与常驻 Web 偏好中心**并发读写**此文件（决策①），需防撕裂。
2. **配置**：
   - 长度档位 → top_n 映射写入 `config/settings.py`（默认 `brief=5` / `standard=15` / `comprehensive=40`，可调）。
   - 全局 `keywords.yaml` / `categories.yaml` 作**默认模板**：用户未自定义时回退。
3. **迁移**：由 `recipients.yaml` + 全局关键词种子出一版 `users.jsonl`（一次性脚本或文档化步骤）；`recipients.yaml` 退役。
4. **管线改 per-user fan-out**（核心）：
   - `load_users`（active）→ `fetch(所有用户分类并集，一次)` → 各用户 `dedup(user seen)` + `filter(user keywords, tier→top_n)` → 选中并集 `summarize 一次`（共享 `summary_cache: dict[arxiv_id, PaperSummary]`）→ 各用户 `assemble(自己的长度)` → `deliver(自己的渠道)` → `persist(user seen / 归档)`。
   - `DigestState` 演进：加 `users`、`summary_cache`、`user_digests`（per-user 的选中/报告/投递状态分通道存放）。
5. **per-user 持久化**：`Store` 路径参数化到 `data/users/<user_id>/{seen.jsonl, archive/}`；`build_store(user)`。
6. **per-user 投递**：`EmailNotifier` 改单收件人（每个用户一封，便于个性化主题，并为 S6 退订头铺路）；ilink 按用户 `ilink_user_id`。
7. **空结果策略 per-user**：每个用户独立判定占位/跳过（沿用 `EMPTY_RESULT_STRATEGY`）。
8. **测试**：UserStore 读写/原子重写；per-user 过滤产出差异；summarize 跨用户去重（同一篇只抽一次）；单用户失败隔离。

## 锁定决策

- 抓取所有用户分类**并集一次**；选中论文**并集只 summarize 一次**（per-paper，跨用户共享）。
- `seen-id` 与归档**降为 per-user**。
- 全局 yaml 作默认模板，用户未填则回退；"改配置即生效"对默认值仍成立。
- fan-out 机制：用户数小，**Python 外层循环复用 per-user 子图**即可；LangGraph Send API 留作 S4.2（per-paper 并行抽取）协同时再上，不在本阶段强制。
- 长度档位映射写配置，给默认值。

## 实施提示

- 复用纯函数 `filter_papers`：把用户 flat `keywords` 包成单组 `{"user": [...]}` 传入，免改过滤逻辑。
- `summarize` 只对"选中并集"做一次，结果存 `summary_cache`；各用户报告从 cache 取，不重复调用 LLM——日志打印"抽取 N 篇（去重前 M 篇待抽）"以便验证。
- 投递/seen 隔离沿用 S2 语义，但落到**单用户**维度：某用户全渠道失败 → 跳过**该用户**的 seen 标记（次日可重投），不影响其他用户。
- per-user 循环内**单用户异常要隔离**（一个用户出错不拖垮整批），记日志；`main.py` 顶层捕获仍是最后兜底。
- 依赖注入沿用 §7：UserStore、档位映射经 `settings` 注入，图逻辑不直接读 env。

## 验收清单

- [ ] 两个关键词不同的用户 → 收到**内容不同**的日报。
- [ ] 不同 `length` 档位 → 篇数不同（brief < standard < comprehensive）。
- [ ] 同一篇被多个用户命中 → **只 summarize 一次**（日志可证），各自都收到。
- [ ] 单用户投递失败不影响其他用户；其 `seen` 不被错误标记，次日可重投。
- [ ] 新增/修改用户（编辑 `users.jsonl`）即生效，无需改代码。
- [ ] 抓取仍守礼貌爬取（分类并集去重后逐个拉、≥3s 间隔）。
- [ ] 不回归 S0–S3 验收与接口契约；S2 的去重/落地语义在 per-user 维度成立。

## 产出 / 交接

千人千面的日报 Agent。本阶段偏好**由管理员维护 `users.jsonl`**；用户自助退订 / 改偏好（经邮件回信）留 S6。`UserProfile` / `UserStore` 即 S6 的基座。
