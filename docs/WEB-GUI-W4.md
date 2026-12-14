# W4：Agent 交接 / 报告 / 选题

> 状态：**W4 已正式签收（2026-12-14，验收基准 `11b9782`），Phase 3 本地 Web GUI 首版验收通过**。本阶段复用已签收的 analyze/collect/report 业务能力，新增 Web 交接 API、Agent 页面、选题 overlay 与导出。

## 范围

- 生成 Agent 任务书；
- 检测 `analysis/out` 返回；
- 收集校验并展示通过、拒绝、材料不足；
- 生成/浏览报告；
- 选题采用/备注；
- 导出报告、CSV、JSONL、验收表。

## API

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/runs/{run_id}/agent` | 交接状态、任务书/输出/拒绝/Q13 |
| POST | `/api/runs/{run_id}/agent/emit-jobs` | 生成任务书并记录 `analyze_jobs` 执行 |
| POST | `/api/runs/{run_id}/agent/collect` | 收集校验并记录 `analyze_collect` 执行 |
| POST | `/api/runs/{run_id}/report` | 生成报告与导出文件 |
| GET | `/api/runs/{run_id}/report` | 报告 Markdown（已有） |
| GET | `/api/runs/{run_id}/agent/jobs/{bvid}` | 任务书内容 |
| GET | `/api/runs/{run_id}/agent/rejected/{bvid}` | 拒绝 JSON |
| GET/PUT | `/api/runs/{run_id}/curation[/{bvid}]` | 选题 overlay |
| GET | `/api/runs/{run_id}/curation/export` | 选题清单 CSV 导出 |
| GET | `/api/runs/{run_id}/exports[/{name}]` | 导出列表与下载；报告/验收表校验当前批次 |

## 前端

- `AgentView.vue`：生成任务书、检测返回、收集校验、拒绝记录、生成报告、选题采用/暂存/弃用、导出文件；
- `ReportView.vue`：无报告时降级显示并可直接生成，保留 Agent 交接入口；
- `ReportView.vue`：沿用报告浏览；
- 入口：运行页“Agent 交接”。

## 状态

`jobs_missing → awaiting_agent → partial_return → collect_ready → collected | partial_rejected | failed`

- 默认任务书策略与 CLI 一致为 `hybrid`；
- Web 收集记录 `batch`、`agent_wait`，报告记录 `batch/formats`；
- 短任务与直接接口共用 `analysis/.write.lock` 和运行保护检查；
- 四类导出统一校验批次、格式与内容；
- 选题未提交 `note` 时保留原备注；支持 `If-Match: revision` 并发冲突；轮询同步备注与 revision，草稿固定编辑起点。

## 验证

- `tests/test_web_w4.py`：M4 与 AI编程副本上的 Agent 状态、报告、导出、选题、生成任务书、收集校验与报告；
- `tests/test_w4_review.py`：审核方 19 条反向回归（默认策略、批次/A6、交接状态、四类导出、运行保护、拒收语义、备注保留）；
- `tests/test_w4_review_1035784.py`：审核方 15 条反向回归（等锁标记、失败重试 A6、预算口径、部分收集、独立格式导出、同 BV 新批次、重复行）；
- `tests/test_w4_browser_1035784.py`：审核方浏览器完整闭环（重生成、拒收重试、JSONL 下载、备注回填与刷新）；
- `tests/test_w4_review_96310cd.py`：审核方 14 条反向回归（恢复清理、产物指纹、CLI 部分收集、预算、素材不足、拒收详情）；
- `tests/test_w4_browser_96310cd.py`：双窗口备注与批次摘要浏览器回归；
- `tests/test_w4_review_56e1892.py`：审核方 10 条反向回归（入队后恢复标记、旧归档首次重跑）；
- `tests/test_w4_browser_56e1892.py`：零版本草稿冲突、CLI 收集统计、跨批次异常隔离浏览器回归；
- `tests/test_w4_review_e06ccb3.py`：当前批次拒收归属、缺批次旧归档回归；
- `tests/test_w4_browser_e06ccb3.py`：同窗口状态+备注与当前批次拒收明细浏览器回归；
- `tests/test_w4_review_82638aa.py`：空收集失败保留旧下载、榜单外文件不占用待处理回归；
- `tests/test_w4_browser_82638aa.py`：双窗口草稿+状态组合并发覆盖浏览器回归；
- `tests/test_w4_review_11b9782.py`：旧版本部分收集归档统计兼容回归（8 条）；
- `frontend/e2e/w4-agent.mjs`：Agent 页面与报告页面浏览器验收；
- 复用 CLI `emit_jobs`/`collect`/`write_outputs`，任务执行记录写入同一 manifest；
- W4 签收基准（`11b9782`）：全套 pytest **425 passed, 1 skipped**；W4 专项 **76/76**；W1–W3 回归通过；
- 签收后非阻塞归档补充：新增 `test_w4_review_11b9782.py` 8 条兼容回归，最新全套 **433 passed, 1 skipped**；W4 专项 **84**；
- 前端构建产物与入库 `bili_radar/web/static` 哈希一致；
- W4 Playwright Agent/报告页面通过。

## 正式签收

- 签收日期：2026-12-14
- 验收基准提交：`11b9782`
- 结论：W4「Agent 交接/报告/选题」正式签收；Phase 3 本地 Web GUI 首版 W1–W4 全部验收通过。
- 归档提交：见本次提交（在 `11b9782` 之后）。
- 非阻塞归档补充：旧版本部分收集归档统计兼容（缺少逐条拒收/素材不足标识时保留历史统计限制说明）、榜内拒收与榜外异常分开展示、验收文档数量校正。

## 边界

- 首版不调用模型，不要求 API Key；
- Agent 输出写入 `analysis/out/`，GUI 不直接编辑正式分析；
- 运行级停止/恢复保护标记存在时拒绝交接写操作。
