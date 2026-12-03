# S1 — 投递接通

> 共享规格见 `00-overview.md`。前置：S0 完成（链路能跑、能打印日报）。
> 目标：把 stdout 版日报真正**投递出去**——SMTP 邮件 + 微信 ClawBot ilink，先发给本人。

---

## 背景

S0 已能产出日报内容，但只打印。S1 把投递闭环接上，让你「真·收到日报」。这是验证两个外部通道凭据与契约的关键一步，仍只跑单分类、不做去重/落地。

## 范围（做什么）

1. **assemble_report 升级**：产出 **markdown + 纯文本**两种形态（见 `DigestState.report_markdown` / `report_plaintext`）。
   - markdown：标题 + 分组（按方向/分类）+ 每篇 `core_contribution` + 可点链接。
   - 纯文本：精简版，适配 IM 形态。
2. **notifiers.py**：`Notifier` 抽象 + 两个实现（接口签名见 00 §5）。
   - **EmailNotifier（SMTP）**：`smtplib` + `email`，发 HTML/markdown 渲染的完整日报。凭据走 `.env`（SMTP host/port/user/password、发件人）。收件名单读 `config/recipients.yaml`（S1 先填本人一个邮箱）。
   - **IlinkNotifier（ClawBot）**：复用 `wechat_clawbot` API（参考 `local/clawbot-sample.py`）。正文发**纯文本精简版**；`attachment_path` 非空时附带完整 markdown/HTML 文件。凭据 `CLAWBOT_API_URL` / `CLAWBOT_API_TOKEN` 走 `.env`。
3. **deliver 节点**：依次调用两个 Notifier，**逐渠道隔离**异常，结果写入 `delivery_status`（`{"email": "ok"/"err:...", "ilink": "ok"/"err:..."}`），并打日志。
4. **graph 接线**：`... → assemble_report → deliver → END`。
5. **settings.py**：补 SMTP 与 ilink 凭据注入；`.env.example` 增加对应字段。

## 锁定决策

- 邮件 = 裸 SMTP；微信 = 纯文本 + 可选文件附件。
- 单渠道失败不阻塞另一渠道，仅记录，不做重试编排（重试留 S4）。
- 仍单分类、无去重、无持久化。

## 实施提示

- ilink 附件：先确认 `wechat_clawbot` 是否支持文件 item；若 S1 暂不可用，先发纯文本、`attachment_path` 留空，附件作为本阶段可降级项（不阻塞验收）。
- SMTP 进垃圾箱风险此阶段先不处理（S4 再评估事务邮件服务）。
- 邮件 HTML 渲染：可由 markdown 转 HTML（如 `markdown` 库），或直接构造简单 HTML。

## 验收清单

- [ ] 本人邮箱收到日报，HTML/markdown 渲染正常、链接可点。
- [ ] 微信 ClawBot 收到纯文本精简版（附件可用则一并收到完整文件）。
- [ ] 故意让一个渠道凭据错误时，另一渠道仍成功，`delivery_status` 准确反映两者状态，日志可定位失败。
- [ ] 凭据全部来自 `.env`，代码无硬编码密钥。

## 产出 / 交接

双渠道可投递的日报。S2 扩多分类并加去重/落地。
