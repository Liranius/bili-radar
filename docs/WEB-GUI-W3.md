# W3：任务创建与后台执行

> 状态：**实现完成，待 W3 复审**。W3 开始允许在 `data/runs` 创建新运行；复核 overlay 仍只写 `data/gui/<run_id>/`。

## 1. 范围

- 关键词研究：`keyword + days + limit`；
- 排行榜研究：`rid + limit`；
- 后台流水线：`discover → fetch → transcribe`；
- 任务持久化、单 worker、SSE 进度；
- 任务取消、失败、启动恢复、断点续跑；
- 任务创建幂等、单运行/单重型任务限制；
- 请求预算与平台拦截状态；
- GUI 与现有 CLI 运行目录兼容；
- 离线 API、CLI 与 Playwright 回归。

W4 的 Agent 交接、报告生成与选题不在本阶段。

## 2. 任务模型

`data/state/tasks.sqlite`：

```json
{
  "task_id": "uuid",
  "run_id": "20261212T...",
  "type": "pipeline|discover|fetch|transcribe",
  "status": "queued|running|succeeded|failed|canceled|interrupted",
  "phase": "queued|discover|fetch|transcribe|done|blocked|failed|canceled|interrupted",
  "progress": 0.0,
  "params": {},
  "result": {},
  "error": "",
  "created_at": "...",
  "started_at": "...",
  "ended_at": "..."
}
```

- 状态转换：`queued → running → succeeded|failed|canceled|interrupted`；
- 启动时将所有残留 `running` 标为 `interrupted`；
- 同一运行仅允许一个活跃任务；同一时间只允许一个重型任务；
- 重复 `Idempotency-Key` 返回同一任务。

## 3. API

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/runs` | 创建运行 + pipeline 任务；`Idempotency-Key` |
| POST | `/api/tasks` | 对已有运行创建任务 |
| GET | `/api/tasks` | 最近任务 |
| GET | `/api/tasks/{id}` | 任务快照 |
| POST | `/api/tasks/{id}/cancel` | 取消 |
| POST | `/api/tasks/{id}/resume` | 失败/取消/中断后恢复 |
| GET | `/api/tasks/{id}/events` | SSE；支持 `Last-Event-ID` |
| GET | `/api/state/limits` | 今日预算/拦截状态 |

任务错误统一：

```json
{"error": {"code": "invalid_parameter|conflict|not_found", "message": "..."}}
```

## 4. 执行与恢复

- 关键词：`discover()`；
- 排行榜：`discover_ranking()`；
- `fetch_run()`、`transcribe_run()` 复用现有 CLI 实现；
- 取消：置为 `canceled`，worker 在阶段边界停止；已产生产物保留；
- 恢复：复制原任务参数创建新任务；已有 `videos.json`、`enrich/`、`transcripts/` 由现有阶段逻辑跳过/续跑；
- 预算耗尽/平台拦截：任务 `failed`，`phase=blocked`，记录原因；不删除部分产物；
- 任务成功后才在 UI 显示“打开运行”。

## 5. 前端

- Dashboard 新建研究表单：关键词/排行榜、天数/条数/rid；
- 当前任务卡片：状态、阶段、进度、错误、取消/恢复/打开运行；
- SSE `progress`/`succeeded`/`failed`/`canceled`/`end`；
- `localStorage` 保存最后 task_id，刷新后恢复任务快照；
- EventSource 使用同源 Cookie 鉴权；
- 预算耗尽/平台拦截显示错误提示。

## 6. 验证

- `tests/test_web_w3.py`：
  - `test_create_run_idempotency_and_artifacts`
  - `test_cancel_and_resume_task`
  - `test_task_sse_progress_and_end`（含 Last-Event-ID 重连）
  - `test_cancel_running_task_does_not_become_success`
  - `test_single_heavy_task_conflict_and_failure_status`
  - `test_running_task_interrupted_on_app_start`
  - `test_real_pipeline_calls_discover_fetch_transcribe`
  - `test_invalid_task_parameters`
  - `test_create_task_for_existing_run_and_idempotency`
- 当前全套 pytest：**295 passed, 1 skipped**（W1 25、W2 25、W3 9，另有基础回归）
- `frontend/e2e/w3-smoke.mjs`：
  - 关键词任务创建、成功、刷新恢复；
  - 排行榜任务创建；
  - 任务列表状态。

## 7. 已知边界

- 首版 worker 为 Web 进程内单线程执行器；进程退出后运行中任务标为 `interrupted`，由用户恢复；
- 取消只在阶段边界检查；转写阶段的细粒度中断留待后续优化；
- 真实网络/ASR 不在离线回归中执行；测试使用 stub 及 monkeypatch 流水线；
- 运行产物格式与 CLI 完全一致，`bili-radar metrics/fetch/transcribe` 仍可继续操作新建运行。
