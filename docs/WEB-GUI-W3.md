# W3：任务创建与后台执行

> 状态：**W3 已正式签收（2026-12-13，基准提交 `8a46000`）**。
>
> 最后一项 P1（启动清理路径遗漏跨进程 finalizing 保护）已关闭；六条 finalizing 回归连续三轮 18/18 通过，W3 专项 63/63，全套 349 passed、1 skipped。W3 开始允许在 `data/runs` 创建新运行；复核 overlay 仍只写 `data/gui/<run_id>/`。当前已按复审意见完成冻结榜单、取消中、跨进程租约、预算、产物契约整改。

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

- 状态转换：`queued → running → succeeded|failed`；取消为 `running → canceling → canceled`；
- `canceling` 仍占用执行名额，worker 确认阶段结束后才进入 `canceled`；
- 同一运行仅允许一个活跃任务；同一时间只允许一个重型任务；
- 任务库记录 worker 所有权与心跳；初始化只将心跳过期的 `running/canceling` 标为 `interrupted`，避免第二个 Web 进程误伤存活任务；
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
- 取消：先置为 `canceling`，worker 在阶段边界停止后置为 `canceled`；已产生产物保留；
- 取消期间出现阶段异常仍归为 `canceled`，不会覆盖为 `failed`；
- 恢复：复制原任务参数创建新任务；已有有效 `videos.json`（非 `queued` 占位）视为冻结榜单，跳过发现；已有 `enrich/`、`transcripts/` 由现有阶段逻辑跳过/续跑；
- 已有冻结榜单禁止通过 `/api/tasks` 的 `discover/pipeline` 隐式覆盖；需要重新发现必须新建运行；
- 预算耗尽/平台拦截：创建/恢复前检查共享预算并前置拒绝；运行中停止任务 `failed`，`phase=blocked`，保留部分发现结果与停止原因；
- 停止标记：当前有效 `discovery/stopped.json` 阻止 CLI 下游；恢复提交期间写绑定 `task_id/worker_id` 的 `discovery/recovery-pending.json` 与 `recovery-finalizing.json`，清理 pending 后提交成功，再移除 finalizing；CLI 对两者均拒绝；启动/回收阶段单个保护文件异常只保留该运行保护，不影响其他运行与服务启动；startup 只处理该 pending 所属任务的已终态记录，运行/取消中任务不清理；心跳回收使用 `BEGIN IMMEDIATE` + 条件 UPDATE，只回收仍 running/canceling 且心跳仍过期的任务；回收 interrupted 后同步核对所属 pending，新恢复任务启动时消费旧 pending；清理/提交异常时保留停止与当前保护标记（pending/finalizing），CLI 对 pending/stopped/finalizing 均拒绝；原停止记录移入 `discovery/stopped-history/` 并写入 `manifest.stages.discover.stop_history`；
- 部分候选恢复：保留 `coverage=partial` 事实，不标为完整发现；解除停止标记后允许下游及 A6 使用现有部分样本；
- 合法空排行榜：`coverage.value=empty` 视为成功空样本，跳过 fetch/transcribe；
- 任务成功后才在 UI 显示“打开运行”。

## 5. 前端

- Dashboard 新建研究表单：关键词/排行榜、天数/条数/rid；
- 当前任务卡片：状态、阶段、进度、错误、取消/恢复/打开运行；
- SSE `progress`/`succeeded`/`failed`/`canceled`/`end`；
- `localStorage` 保存最后 task_id，刷新后恢复任务快照；
- EventSource 使用同源 Cookie 鉴权；
- 预算耗尽/平台拦截显示错误提示。

## 6. 验证

- `tests/test_web_w3.py`（9）：
  - `test_create_run_idempotency_and_artifacts`
  - `test_cancel_and_resume_task`
  - `test_task_sse_progress_and_end`
  - `test_single_heavy_task_conflict_and_failure_status`
  - `test_running_task_interrupted_on_app_start`
  - `test_real_pipeline_calls_discover_fetch_transcribe`
  - `test_invalid_task_parameters`
  - `test_cancel_running_task_does_not_become_success`
  - `test_create_task_for_existing_run_and_idempotency`
- `tests/test_web_w3_review.py`（43）：
  - `test_resume_frozen_does_not_rediscover`
  - `test_budget_precheck_and_partial_discovery`
  - `test_gui_artifacts_match_cli_contract`
  - `test_idempotent_concurrent_creation_has_no_orphan_run`
  - `test_cancel_running_is_canceling_then_terminal`
  - `test_store_heartbeat_prevents_other_process_interrupt`
  - `test_empty_ranking_completes_without_fetch`
  - `test_cancel_during_stage_exception_stays_canceled`
  - `test_m4_frozen_run_rejects_empty_discover_params`
  - `test_two_process_heartbeat_and_real_exit`
  - `test_resume_failed_canceled_interrupted_keeps_frozen_videos`
  - `test_concurrent_different_keys_only_one_run`
  - `test_existing_run_duplicate_idempotency_while_running`
  - `test_zero_candidate_failure_is_not_success_and_can_rediscover`
  - `test_failed_fetch_has_execution_record`
  - `test_unfrozen_run_inherits_all_query_fields`
  - `test_cancel_at_success_boundary_finishes_canceled`
  - `test_discover_stop_records_failed_execution`
  - `test_real_web_service_exit_and_immediate_restart`（真实独立 Web 服务进程）
  - `test_queued_placeholder_cannot_be_treated_as_empty`
  - `test_old_success_execution_does_not_mask_new_fetch_failure`
  - `test_resume_clears_stop_marker_and_cli_can_emit_jobs`
  - `test_partial_frozen_recovery_clears_stop_but_keeps_partial`
  - `test_ranking_budget_exception_writes_stop_and_failed_execution`
  - `test_source_conflict_rejected`
  - `test_cancel_preserves_partial_result_and_requests`
  - `test_partial_fetch_result_is_partial_and_retryable`
  - `test_discover_cancel_after_result_records_execution_and_stop`
  - `test_discover_cancel_normal_result_recorded_and_resumable`
  - `test_success_commit_failure_keeps_stop_and_cli_rejects`
  - `test_stop_history_write_failure_keeps_stop`
  - `test_manifest_cleanup_failure_keeps_stop`
  - `test_pending_for_other_owner_survives_startup`
  - `test_failed_owner_pending_restores_stop_on_startup`
  - `test_page_failed_and_cancel_records_failed_execution`
  - `test_legacy_pending_cleanup_failure_does_not_leave_running`
  - `test_reaper_cross_process_race_conditions`（独立进程 + 共享 SQLite）
  - `test_legacy_reaper_is_detected_by_synchronized_race`
  - `test_pending_three_recovery_sequence`
  - `test_success_is_not_published_before_pending_cleanup`
  - `test_real_pending_delete_failures_then_third_recovery`
  - `test_finalizing_marker_blocks_cli_before_success`
  - `test_startup_survives_busy_finalizing_file`
- `tests/test_web_w3_cli_parity.py`（1）：
  - `test_cli_and_gui_discovery_artifact_contract`（真实 CLI 阶段 + Web 阶段，模拟外部发现）
- `tests/test_w3_reap_review.py`（4，参数化）：真实独立进程并发回收测试
- `tests/test_w3_finalizing_review.py`（4）：finalizing 归属、解锁重试与活跃 worker 保护
- `tests/test_w3_finalizing_process_review.py`（2）：双进程 finalizing 收尾保护
- 当前全套 pytest：**349 passed, 1 skipped**（W1 25、W2 25、W3 63，另有基础回归）
- `frontend/e2e/w3-resume.mjs`：创建→取消→恢复→新任务成功→刷新→localStorage 更新；
- `frontend/e2e/w3-smoke.mjs`：
  - 关键词任务创建、成功、刷新恢复；
  - 排行榜任务创建；
  - 任务列表状态。

## 7. 已知边界

- worker 仍为 Web 进程内单线程执行器；通过 SQLite `worker_id + heartbeat_epoch` 租约与跨进程协调锁满足单重型任务约束；进程退出后仅在心跳过期后标 `interrupted`；
- 取消只在阶段边界检查；转写阶段的细粒度中断留待后续优化；
- 真实网络/ASR 不在离线回归中执行；测试使用 stub 及 monkeypatch 流水线；
- 阶段产物落盘与 CLI 契约对齐：排行榜独立 `discovery/ranking-*.json`、manifest stages/executions、请求统计与任务 result；
- `execution.requests` 为该阶段结束时的累计请求数；任务 `result.requests` 为最终累计值；取消任务保留已完成阶段的部分 result；
- 采集/转写存在失败条目时任务状态仍 success，但 `result.status=partial` 并写入 `retryable`；
- 运行产物格式与 CLI 完全一致，`bili-radar metrics/fetch/transcribe` 仍可继续操作新建运行。
