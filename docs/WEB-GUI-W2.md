# Web GUI W2：文稿、证据、音频定位、人工复核与 A8-L

> 状态：**W2 已正式签收（2026-12-12，`c0da79b`）**。W2 不写 `data/runs`；复核、校订和 A8-L 派生结果只写 `data/gui/<run_id>/`。

## 1. 实现范围

- 视频文稿分 P、时间戳、点击定位音频；
- 本地 m4a 音频播放，支持 HTTP Range；
- 证据列表与 E-ID 回查；
- 语言分类 L/N/M/U、抽听窗口、语言区间、判断依据；
- 质量复核：文稿时间戳、pass/fail/pending、人工校订；
- 复核 revision 追加、If-Match 并发保护、审计事件；
- 音频/文稿 SHA-256 指纹，指纹变化自动标 stale；
- A8/A8-L 指标计算：M4 复现 4/5=80%；
- M4 归档从本机 data/private-acceptance/M4-20261205 导入：`M4-P1-review.json` + `M4-A8-L-recalculation.json` → overlay；
- 复核中心页面、RunView 指标、ReportView 指标、CLI `metrics`。

## 2. Overlay

```text
data/gui/<run_id>/
  reviews/
    language/<bvid>.json
    transcript/<bvid>.json
    events.jsonl
  a8l.json          # 派生快照；写入复核/导入后更新，接口实时计算为准
  # SQLite review_index 同步记录 kind/revision/status
```

复核文件保存 `revisions[]`，当前指针为最后一条；写入使用临时文件原子替换。正式运行目录、分析、报告、验收表保持只读。

## 3. API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/runs/{run_id}/videos/{bvid}/transcript?page=1` | 分 P 文稿、时间戳 |
| GET | `/api/runs/{run_id}/videos/{bvid}/evidence` | E-ID/证据 |
| GET | `/api/runs/{run_id}/videos/{bvid}/audio?page=1` | m4a，支持 Range |
| GET | `/api/runs/{run_id}/reviews` | 复核列表 + A8-L |
| GET | `/api/runs/{run_id}/reviews/{kind}/{bvid}` | revision 历史 |
| PUT | `/api/runs/{run_id}/reviews/language/{bvid}` | 语言分类；`If-Match` revision |
| PUT | `/api/runs/{run_id}/reviews/transcript/{bvid}` | 质量复核/校订（`/quality/{bvid}` 为兼容别名） |
| POST | `/api/runs/{run_id}/reviews/import` | 导入 M4 归档 |
| GET | `/api/runs/{run_id}/metrics/a8l` | A8-L 计算 |
| POST | `/api/index/rebuild` | 重建索引 |

写入均要求本地 token；`If-Match` 不匹配返回 409。

## 4. A8-L 契约

- 仅全站排行榜 `rid=0` 适用；关键词、分区榜 `not_applicable`；
- 分母：已有 L/M 分类且未被移出；
- 分子：A8 达标 + 质量 pass + 指纹未 stale；
- U 存在 → `in_progress`；分母 0 → `no_language_samples`；分母 <5 → `sample_insufficient`；
- 阈值 70%，最低样本 5；
- 指纹变化 → `stale`，旧复核保留历史但不计分子。

M4 导入后：

```text
status=pass
A8=4/10
A8-L=4/5=80%
L=4 M=1 N=5 U=0
rank4 179 字：分母保留、分子不计
rank8：两处人工校订可回查
```

## 5. 启动与 CLI

```bash
python -m pip install -e '.[web]'
bili-radar web                 # 默认 data/gui 作为 overlay
bili-radar web --gui-dir data/gui
```

`bili-radar web` 默认监听 `127.0.0.1:8765`，从终端输出带 token 的 URL 打开。

```bash
bili-radar reviews import --run-dir <run_dir> --gui-dir data/gui
bili-radar metrics --run-dir <run_dir> --gui-dir data/gui
```

输出 JSON A8-L；M4 应为 `numerator=4, denominator=5, status=pass`。

## 6. 验证

- W2 API：文稿/证据/音频 Range、复核写入/CAS、M4 导入、A8-L、指纹 stale；
- Playwright：复核中心、质量复核、rank8 校订、音频/文稿定位、路由切换；
- 源运行哈希前后一致；
- 全量 pytest：**285 passed, 1 skipped**（W2 实现时点）；
- 唯一 skip：Windows 单文件符号链接权限限制。

工作台归档截图仅保存在本机。

## 7. 复审整改记录

- P1-1：按 `page` 选择音频源；文稿/证据/claims 锚点统一 `page+time`；无锚点证据不跳转；rank8 全量 350 段可定位；复核表单默认窗口按当前分 P 时长生成，语言/质量保存 page 与试听一致；
- P1-2：ReviewView 详情请求序号保护 + `loadedRunId/loadedBvid` 保存目标校验；延迟/乱序响应丢弃；切换视频重置到语言分类，未分类/N/U 不展示质量文稿；
- P1-3：归档 `clip_reviews` 全量导入；原始分类/质量结论与正式 A8、分母、分子双向校验；导入与人工保存共用运行级文件锁，整批写入失败只回滚本次导入，不删除并发进程人工记录；
- P1-4：服务端严格校验顶层/子记录分 P、时间范围、语言区间、校订 ASR 与文稿段一致性、clips 判定；质量复核必须携带并匹配当前 `language_revision` 及同一分 P；冲突返回 409；复核中心/视频列表/视频详情/待复核筛选/A8-L 共用质量有效性判定；表单按 `quality_current_status` 回填 pass/fail/pending，pending 不标记 done；
- P2-1：A8-L 增加 `denominator_detail` / `numerator_detail` / `excluded_detail`，rank4 在分母明细、不在分子明细；`included` 保留分子明细兼容语义，`excluded` 为非分子明细；
- P2-2：`Range: bytes=-N` 返回文件末尾 N 字节。

## 8. 已执行验证

- 复核写入/导入后同步 `a8l.json` 与 SQLite `review_index`；`/report`、`/acceptance` API 也返回同一 A8-L 摘要。
- `tests/test_web_w2.py`：
  - `test_transcript_evidence_and_audio_range`
  - `test_review_overlay_write_cas_and_a8l_import`
  - `test_review_fingerprint_stale`
  - `test_review_stale_after_transcript_change_in_copy`
  - `test_stale_non_language_review_does_not_break_a8l`
  - `test_m4_import_uses_source_audio_fingerprint`
  - `test_quality_review_recalculates_a8l`
  - `test_cli_reviews_import_m4`
  - `test_import_clips_and_noop_save_preserves_basis`
  - `test_import_rejects_quality_conflict_before_writing`
  - `test_invalid_reviews_are_rejected_without_mutation`（补齐有效 `language_revision`，并另有具体拒收原因断言）
  - `test_invalid_child_pages_do_not_change_a8l`
  - `test_import_rejects_bad_clip_atomically`
  - `test_import_rejects_bidirectional_conflicts`
  - `test_non_integer_pages_rejected`
  - `test_language_change_invalidates_old_quality`
  - `test_quality_requires_current_language_stage_and_page`
  - `test_import_rolls_back_mid_write_failure`
  - `test_import_does_not_rollback_concurrent_manual_save`
  - `test_stale_quality_revision_rejected`
  - `test_cli_import_does_not_rollback_web_save_cross_process`
  - `test_pending_quality_is_not_marked_done`
  - `test_quality_requires_language_revision`
  - `test_invalid_reason_messages_are_specific`
  - `test_run_lock_releases_thread_after_open_failure`（签收后 P2 修复）
  - `test_invalid_reason_messages_are_specific`
  - `test_run_lock_releases_thread_after_open_failure`（签收后 P2 修复）
- `bili-radar metrics` CLI 与 API 均验证 4/5；
- P1-1 不等长分 P：P1=352 秒、P2=220 秒，P2 窗口 0–30/88–132/190–220，语言区间/质量校订 page=2；P1/P2 往返恢复各自记录；
- P1-2 非整数/非法页码：顶层与子记录 1.5/0/999 均 400，不改变 A8-L / revision / events；
- P1-3 写入失败：模拟第 3 条写入异常，回滚新文件与 events，保留导入前记录，故障解除后重试成功；
- P1-3 并发：同一服务内导入暂停期间另一客户端保存第 10 名，导入失败回滚后人工记录与依据仍存在，重试导入后 A8-L 4/5；
- P1-3 跨进程：独立 CLI 进程暂停导入，Web API 保存第 10 名并等待文件锁；CLI 失败回滚后人工记录/依据保留，重试导入成功；
- P1-2 状态回填：有效 pass/fail/pending 重新打开后按 `quality_current_status` 回填；pass/fail 无修改保存保持原状态；显式 pending 后 A8-L 3/5 且进入待复核筛选；
- P1-2 过期质量：页面 A revision=1 提交时页面 B 已 L→N→L(revision=3)，质量保存 409，A8-L 3/5；重新加载并基于 revision=3 重做后恢复 4/5；
- P2-2：`Range: bytes=-100` 返回末尾 100 字节，`Content-Range` 与长度精确；
- P2-1：`denominator_detail=5`、`numerator_detail=4`，rank4 在分母、不在分子。
- M4 导入：`10` 条语言分类、`5` 条质量复核；A8-L `4/5=80%`，`L=4/M=1/N=5/U=0`；
- 空 overlay 独立复验：导入后分母明细为 rank 3/4/5/7/8，分子明细 3/5/7/8；rank8 5 clips、2 corrections、basis 非空；第二次导入 `skipped=15`。
逐字抽听记录仅供本地复核。
- CLI/API 一致性：`bili-radar metrics` 与 `/api/runs/<id>/metrics/a8l` 均为 `4/5 pass`。
- Playwright：复核中心、质量复核、rank8（含第 347 段尾部校订定位）、音频/文稿定位、路由切换、报告 A8-L；
- Playwright 双页面质量专项：`w2-stale-quality.mjs`（L→N→L、旧表单 409、A8-L 3/5、重做后 4/5）；
- Playwright P2 表单专项：`w2-p2-review.mjs`（选择 P2、默认窗口按 P2 时长、语言/质量保存 page=2、重读一致）；
- Playwright 专项：
  - `w2-audio.mjs`：P1/P2 来源、弹幕 `time_s`、无锚点证据不跳转；
  - `w2-race.mjs`：延迟 rank3 后切回 rank8，标题/音频/PUT 目标一致。
- 全套 pytest：**285 passed, 1 skipped**；
- 两份真实运行副本 357 个文件：API 文稿/证据/音频/A8-L/复核访问前后哈希与 mtime 一致；
- 三份 M4/AI/旧归档源数据未被 overlay 写入。

## 9. W2 验收记录（正式签收）

| 编号 | 结果 |
|---|---|
| W2-A1 | 文稿/证据/音频 Range API 与视频页；音频 m4a 可播放 |
| W2-A2 | 语言 L/N/M/U + 质量 pass/fail/pending + 校订；语言分类页不显示 ASR 字符/覆盖率 |
| W2-A3 | revisions 追加、If-Match 428/409、events.jsonl |
| W2-A4 | audio/transcript SHA-256；文稿变化后 A8-L `stale` |
| W2-A5 | M4 导入后 A8-L 4/5=80%，L=4/M=1/N=5/U=0 |
| W2-A6 | rank8 两处校订可回查 |
| W2-A7 | CLI `metrics`、API、RunView、ReportView 均为 4/5 |
| W2-A8 | 运行目录只读；overlay 在 data/gui 可重建 |
| W2-A9 | Playwright 复核/音频/路由/报告回归通过 |

正式签收：2026-12-12，基于 `c0da79b`；W2-A1 至 W2-A9 全部通过。

签收后非阻塞 P2：`_RunFileLock.__enter__` 文件锁获取异常时需释放已取得的线程锁；已在 W3 初期修复并补回归 `test_run_lock_releases_thread_after_open_failure`。

W3 已获授权启动；W3 新建任务、后台队列、SSE、取消/恢复与预算风控进入下一阶段。

W2 不包含 W3 新建任务/后台队列；不包含 W4 Agent 交接与报告生成。
