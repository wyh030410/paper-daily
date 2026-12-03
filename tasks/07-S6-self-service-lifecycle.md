# S6 — Web 偏好中心（自助偏好 + 退订）

> 共享规格见 `00-overview.md`（§4.1 用户档案、§4.2 偏好契约）。前置：S5（用户档案 + per-user 管线）已就位。
> 目标：邮件 footer 放一个**每用户令牌链接**，用户点击直达部署在 VPS 上的**自助偏好页**，用表单改关键词 / 长度 / 退订。变更**实时写档案、浏览器当场回显**，无确认邮件；次日日报即生效。

---

## 方案与取舍（已定）

采用标准 newsletter "偏好中心（preference center）"模式，**取代**先前的邮件回信 / IMAP 方案。由此：

- **消掉**：IMAP 轮询、专用回信邮箱、LLM 意图解析、晚间合并回执——决策④（批量回执省额度）的前提随之消失，因为**根本没有确认邮件**。
- **代价**：在 VPS 上跑一个**常驻公网 Web 服务 + TLS**，推翻"纯 cron"；并发文件锁从"保险"变"刚需"。
- **资源**：2GB / 2 核充足（空载 Web 应用 ~60–120MB，DeepSeek 是 API 调用、不本机推理），非瓶颈。

## 安全基线（必须遵守）

1. **令牌即身份，绝不让用户输 email**：footer 链接带每用户**无状态签名令牌**（HMAC / itsdangerous，签 `user_id`，服务端 `PREF_TOKEN_SECRET`）。校验通过即定位用户、只显示其本人设置。杜绝越权（IDOR）/ 订阅名单枚举。
2. **破坏性动作走 POST，不走 GET**：邮件客户端 / 安全网关会**预取**链接；退订必须是页面按钮的 POST（配合 `List-Unsubscribe-Post: One-Click`），GET 只渲染页面。
3. **公网加固**：HTTPS（Caddy 自动证书）、表单 CSRF token、输入校验（关键词条数 / 长度、档位枚举）、限流、不泄堆栈。
4. **令牌长期有效**（链接存在旧邮件里）；轮换 = 换服务端 secret（全体失效）或日后加 per-user salt。

## 关于"共享子图 / 白名单"（修正，请确认）

- **apply 仍是渠道无关的共享核心**：Web 表单是 `PreferenceStore.apply` 的一个前端；未来若加对话式 / 其它前端，复用同一 `apply`（与 §4.2 一致）。
- **白名单 gating 取消**：你最初的"严格白名单"针对的是**随时可交互的 LLM Agent**（能力强、风险高）。现方案换成**受每用户令牌保护、动作闭合的 Web 表单**（只能改自己的关键词 / 长度 / 退订），风险量级完全不同。故对**所有 active 用户**开放自助链接——这正是该方案省掉"非白名单走管理员"特例的价值。`UserProfile.interactive` 字段一并移除。**若你仍想灰度限制（只给部分人链接），告诉我，我加回一个 gating 开关。**

## 范围（做什么）

1. **Web 应用**（FastAPI + uvicorn，Caddy 反代做 TLS）：
   - `GET /prefs?token=…` → 校验令牌 → 渲染**预填当前设置**的表单（关键词、长度档位、订阅状态）。
   - `POST /prefs` → CSRF 校验 → 组装 `PreferenceCommand` → `PreferenceStore.apply` → 落盘 → 回显"已保存"。
   - `GET /unsubscribe?token=…` → 渲染含"确认退订"按钮的页（避免预取误触）。
   - `POST /unsubscribe` → `status=unsubscribed` → 回显；同时作为 `List-Unsubscribe-Post` 一键退订的落点。
2. **令牌模块**：`sign(user_id)` / `verify(token) -> user_id`，纯函数、可单测；secret 经 `settings` 注入。
3. **应用** `PreferenceStore.apply`（共享核心，渠道无关）：校验 → 改档案 → 持久化（S5 `UserStore`，原子重写 + **文件锁**）。Web 与管理员手动同走它。
4. **出站侧改造**（`EmailNotifier`）：
   - 每用户邮件 footer 注入其令牌链接（偏好页 + 退订）。
   - 加 `List-Unsubscribe` + `List-Unsubscribe-Post` 头，指向偏好中心，利于送达与一键退订。
   - 注：per-user footer 要求 `EmailNotifier` 已是单收件人（S5 已改）。
5. **管理员兜底**：管理员仍可直接改 `users.jsonl`（种子用户、特殊处理、移除）；与 Web 共用 `UserStore` / 锁（建议错峰操作）。
6. **部署**：新增常驻 Web 服务的 systemd unit + Caddy 配置 + 子域 DNS；`.env` 加 `PREF_TOKEN_SECRET`、`PUBLIC_BASE_URL`；**日报 cron（S3）不变**。文件锁随 `UserStore` 落地。
7. **测试**：令牌签发 / 校验（含篡改、过期若启用）；`apply` 纯逻辑（校验 / 幂等）；路由（无效令牌被拒、GET 不改状态、POST 改）；CSRF；并发——Web 写 + 日报读 `users.jsonl` 不撕裂。

## 锁定决策

- 入站 = **VPS 上的自助 Web 偏好中心**（常驻服务 + TLS），取代 IMAP / 邮件回信。
- 身份 = **每用户无状态签名令牌**（不输 email）；破坏性动作走 **POST**。
- **无确认邮件**（浏览器回显）→ 决策④的批量回执不再需要。
- `users.jsonl` 共享 + **文件锁（刚需）**；日报 cron 不变。
- `apply` 为渠道无关共享核心；Web 表单是其前端，未来 Agent 复用。
- 白名单 gating 取消（理由见上），管理员手动作兜底。

## 实施提示

- **先落盘后回显**：`apply` 成功才显示"已保存"。
- Web 应用**不导入 LangChain / LangGraph**（那是日报 cron 的重依赖），保持轻量。
- Caddy 自动 Let's Encrypt 最省事；uvicorn 仅监听 localhost，Caddy 反代 443。
- 文件锁：`UserStore` 读-改-写取排他 advisory 锁（`portalocker` 跨平台）；日报读取靠原子重写见到完整文件。
- 令牌 secret 丢失 / 轮换会使旧链接失效——记入运维说明。

## 验收清单

- [ ] 用户点 footer 链接 → 看到**自己**的当前设置，改关键词 / 长度并保存 → 次日日报反映；页面当场确认，无邮件。
- [ ] 篡改 / 伪造令牌 → 被拒，无法访问或修改他人档案。
- [ ] 一键退订（List-Unsubscribe）→ POST 生效；裸 GET / 预取**不**改状态。
- [ ] 退订后次日不再收到。
- [ ] Web 写入与日报 cron 读取并发 → `users.jsonl` 不撕裂（原子重写 + 锁）。
- [ ] Web 服务跑挂自动重启（systemd）；崩溃不影响日报 cron。
- [ ] `apply` 被 Web 与管理员手动两路复用（同一函数）。

## 产出 / 交接

用户经令牌保护的自助 Web 页管理偏好与退订，实时生效、零确认邮件；管理员手动作兜底。交付渠道无关的 `PreferenceStore.apply` 核心 + 一个轻量 Web 前端；未来若加对话式 / 其它前端，复用 `apply`。
