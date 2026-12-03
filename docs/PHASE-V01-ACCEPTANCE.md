# v0.1 文稿能力验收记录（本地 ASR）

- 日期：2026-11-29
- **状态：v0.1 已按本次冻结 Top 10 签收（2026-12-01）。**
  - 第 1 轮复审结论：冻结 Top 10 的 A8 与引文回查通过，v0.1 待四项 P1 修复后签收。
  - 第 2 轮：四项 P1 修复 + 两项 P2 跟进（§7.1）。
  - 第 3 轮：三项 P1 修复 + 6 条 CLI 回归；副本复算 A8 6/10、8219 字（§7.2）。
  - 第 4 轮：A8 明细与引文校验两项关闭；Q13 仍阻塞（§7.3）。
  - 第 5 轮：Q13 改为对最终 `.final.md` 全文检查（标签补末段、弹幕分两处引用两例已封堵），并修复标题含 ` | ` 的收集解析（§7.4）。
  - 第 6 轮：Q13 阈值降为 4 字（覆盖 5 字标签与 4 字短稿），并把“终检通过”设为写出条件；标题即全文的条目跳过任务书并记录原因（§7.5）。
  - 第 7 轮：Q13 改为按内容（3 字公共片段）覆盖，修复重复语句与 3 字标签补齐；报告只统计本轮任务书覆盖的分析（§7.6）。
  - 第 8 轮：Q13 再补“整段可见即算命中”（覆盖 1–2 字尾段）；零任务书批次按空批次统计，历史分析不计入（§7.7）。
  - 第 9 轮：Q13 增加“文段两段可拼接”判定（截断 + 标签、弹幕 + 标签）；旧拒收/素材不足/引文失败也按本轮任务书过滤（§7.8）。
  - 第 10 轮：Q13 改为保守充分条件——任务书缺少原稿任意一个非空白字符即可放行，否则缩减或跳过；拒收计数改以本轮收集记录为准（§7.9）。
  - 第 11 轮：终检扩大到完整 `.final.md`（含输出契约/固定规则）；收集记录按批次 ID 归属（§7.10）。
  - 第 12 轮（签收后跟进）：换稿未收集时，报告显示“待处理”、JSONL 不导出旧引文（§7.12）。
- 运行目录：`archive-47b51ad7e1`
- 继承自：`archive-e3e6c9e7b9`（冻结 Top 10；**未改动、未重采**）
- 方式：`transcribe --source-run <冻结运行>` 新建运行，复制 `videos.json` + `enrich/`，只新增 `audio/` 与 `transcripts/`；随后重新出任务书、10 份文稿级分析、报告。
- 数据边界：音频、完整文稿、置信度只留本地；只向模型发送短片段。未登录、未使用站内字幕。

## 1. 结论

| 验收 | 结果 | 门槛 / 说明 |
|---|---|---|
| A1 元数据完整 | **10/10** | 沿用继承的九项元数据 |
| A2 增强信号 | **7/10（未达标）** | 通用报告统一按 8/10 判定；本次复用 Phase 1 同一冻结榜单与增强素材，沿用该样本已接受的例外（见 §1.1） |
| A3 结构校验 | **10/10** | L1 + 最终 schema 复验均通过 |
| A4 非标题证据 | **10/10** | 19 条 `transcript_observation` + 10 条 `title_claim`，全部 `verified` |
| A5 无依据结论 | **达标** | 0 份整份拒绝、0 条单条引文失败、0 素材不足 |
| A6 运行耗时/成本 | **无法判定** | 继承运行无 discover/fetch 执行记录；A6 规则未改，不伪造 |
| A7 分析叙述 | **达标** | 未命中禁用表述；带锚点的文稿结论允许描述内容本身 |
| **A8 文稿覆盖** | **10/10（达标）** | 门槛 ≥7/10；**按有效分 P 文段复算**字数与覆盖率 |

`report.md` 实测行：`A8 文稿覆盖：10/10（达标，目标 ≥7/10）；有文稿字符合计 13174`。

### 1.1 本期样本口径决定

- **第 8 名 `BV1401747A1A` 保留在冻结 Top 10，分母仍为 10。** 该条音频与文稿可回查，计入 A8；分析文件标 `review_flags=["title_topic_mismatch","manual_review"]`，报告卡片显式提示“标题与口播主题不一致”，归纳 AI 写作内容时排除该条口播（只保留标题结论与 1 条可回查短句）。
- **A2 例外只写入本次验收记录**：实测 7/10，低于 8/10。本次复用 Phase 1 同一冻结榜单与增强素材，沿用该样本已接受的例外。通用报告对所有运行统一按 8/10 判定，本次仍显示 **“7/10，未达标”**。

## 2. A8 明细（按有效文段复算）

| # | BV | 时长(s) | source | 字数 | 覆盖率 | 片段数 | 设备 |
|---:|---|---:|---|---:|---:|---:|---|
| 1 | BV1624BD3A64 | 356 | asr | 2150 | 0.9952 | 180 | cuda int8_float16 |
| 2 | BV1530F2033E | 71 | asr | 326 | 0.9637 | 43 | cuda int8_float16 |
| 3 | BV13FF08C9F0 | 224 | asr | 1196 | 0.9953 | 110 | cuda int8_float16 |
| 4 | BV10705C1748 | 381 | asr | 1283 | 0.9403 | 67 | cuda int8_float16 |
| 5 | BV1B239CE66F | 412 | asr | 1736 | 0.9645 | 187 | cuda int8_float16 |
| 6 | BV197A8D6386 | 267 | asr | 1472 | 0.9711 | 139 | cuda int8_float16 |
| 7 | BV1EE4677A20 | 238 | asr | 1470 | 0.9983 | 165 | cuda int8_float16 |
| 8 | BV1401747A1A | 35 | asr | 265 | 0.9966 | 23 | cuda int8_float16 |
| 9 | BV1CFFF7A6C0 | 379 | asr | 1990 | 0.9349 | 170 | cuda int8_float16 |
| 10 | BV1E86EC93B6 | 241 | asr | 1286 | 0.9963 | 129 | cuda int8_float16 |

- 合计 **13174 字 / 1213 段**，覆盖率最低 93.5%；10 条全部 ≥200 字、≥0.5。
- 判定方式（本轮修正）：`chars` = 有效文段正文字符数之和；`coverage` = 有效文段时长（按分 P 截断）/ 该 P 时长；**不再读取文件里缓存的 `chars`/`coverage`**。清空 `segments` 但保留旧字段时 A8 计为不达标。

## 3. 转写运行数据（真实）

| 项 | 实测 |
|---|---|
| 音频总时长 | 2604 秒（43.4 分钟），10 条全部单 P |
| 转写墙钟 | **599.6 秒**（约 4.3× 实时），含 10 次模型加载 |
| 音频体积 | 38.4 MB（`audio/<bvid>-p1.m4a`，wav 转写后即删） |
| 模型 | faster-whisper `medium`，CUDA `int8_float16`，VAD 开，`beam_size=5`，`language=zh` |
| 请求 | 20 次（每条 playurl + 音频各 1），拦截 0，当日预算 9 → 38 / 300 |
| 失败 | 0 条（无 `download_failed`/`timeout`/`too_few_chars`） |
| 环境 | Python 3.14.5；`ctranslate2 4.9.1` + `nvidia-cublas-cu12 12.9.2.10` + cuDNN 9（wheel 自带）；RTX 3080 Ti Laptop 16G |

## 4. 文稿级抽检（独立复算，不依赖 L2）

抽 3 条（第 5 名 412s / 第 3 名 224s / 第 8 名 35s），每条取进入分析的 `transcript_observation` 与 2 个**未发送**文段。
复算方式：直接读 `transcripts/<bvid>.json` 与 `audio/<bvid>-p1.m4a`；引文做子串比对；用 `ffmpeg -af volumedetect` 测锚点**整段区间**的平均/峰值音量（片段开头可能落在停顿里，只看起点 3 秒会误判静音——首轮就因此在第 4 名上误报过一次，改为整段测量后正常）。

| BV | 类型 | 分 P / 区间 | 引文在该段内 | 锚点音频 mean/max | JSONL/报告一致 |
|---|---|---|---|---|---|
| BV1B239CE66F | 结论 E2 | P1 13.29–19.45s | ✅ | −16.6 / −2.8 dB | ✅ |
| BV1B239CE66F | 结论 E3 | P1 19.45–27.45s | ✅ | −19.6 / −2.2 dB | ✅ |
| BV1B239CE66F | 未发送段 | P1 27.45–28.73s | — | −22.8 dB | 未出现在任务书 |
| BV1B239CE66F | 未发送段 | P1 28.73–30.73s | — | −18.4 dB | 未出现在任务书 |
| BV13FF08C9F0 | 结论 E2 | P1 2.0–4.24s | ✅ | −17.3 / −1.5 dB | ✅ |
| BV13FF08C9F0 | 结论 E3 | P1 19.28–22.04s | ✅ | −17.7 / −1.5 dB | ✅ |
| BV13FF08C9F0 | 未发送段 | P1 4.24–5.92s | — | −16.2 dB | 未出现在任务书 |
| BV13FF08C9F0 | 未发送段 | P1 5.92–7.96s | — | −17.2 dB | 未出现在任务书 |
| BV1401747A1A | 结论 E3 | P1 2.6–3.52s | ✅ | −12.2 / 0.0 dB | ✅ |
| BV1401747A1A | 未发送段 | P1 3.52–5.72s | — | −12.3 dB | 未出现在任务书 |
| BV1401747A1A | 未发送段 | P1 5.72–7.92s | — | −12.6 dB | 未出现在任务书 |

- 5 条被抽结论的锚点区间全部等于本地文稿片段区间，且该段均有语音（mean ≥ −20 dB）。
- 6 个未发送文段均未进入 `final.md`，说明“抽检覆盖未发送素材”不是自证循环。
- **全量机械复算**（同一脚本跑全部 10 条）：19 条 `transcript_observation` + 20 个未发送文段，结论命中、未发送、非静音三项全部为 True。
- 报告证据附录本轮已补齐已验证 hook：29 条结论 + **9 个 hook** 均可按 BV、分 P、起止秒在 `report.md` 回查（另有 1 条视频 hook 为 null）。

原始结果：`tools/spotcheck_transcripts.py` 输出 `data/_probe/spotcheck_all.json`（本地，不提交）。

## 5. 模型输入边界（Q13）

- 证据 40 条 / 825 字（上限 40 条、4000 字）；单视频最多 4 条（上限 8 条），单条最长 120 字。
- 发送的文稿片段合计 31–130 字/条视频，占全稿 1.6%–14.0%；**任一条的 121 字连续窗口都没有出现在 `final.md`**（对 10 份任务书逐一滑窗检查）。
- **文稿防还原（本轮新增）**：同一视频所有已发送片段合起来若覆盖全文，收敛为单个 ≤40 字窗口；窗口仍等于全文（短片）则整条跳过并记 `skipped_reconstructable`。
- 业务输入（schema 之前的部分）无昵称、无 URL、无 rpid；作者与评论者昵称、rpid、完整文稿、证据映射均在本地。
- 报告与 `analysis.jsonl` 的引文、时间锚点与本地证据一致；JSONL 走同一脱敏规则。

## 6. 数据质量问题（如实记录）

1. **第 8 名 `BV1401747A1A` 标题与音频内容不一致**：标题/标签为“工具应该是帮助人的 / AI、写作”，本地 ASR 与评论、弹幕均为**中药材价格与出口标准**的讨论。按 §1.1 决定保留在样本内（分母 10、计入 A8），分析只保留 1 条标题结论 + 1 条可回查短句，并打 `title_topic_mismatch` / `manual_review` 标记。
2. **ASR 错字**（引文一律按原样保留，不做替换）：
   - “或许信息”应为“获取信息”（#1）；
   - “Deep Seek”应为 DeepSeek、“Grockbord”应为 Grok（#2/#7）；
   - “起不资金”应为“启动资金”（#6）；
   - “画电录”疑为“画电路”（#9）；
   - 第 5 名文稿为繁体（模型输出如此）。
3. 第 2 名仅 71 秒、326 字，覆盖率 96%：字数超过 A8 门槛但口播密度偏低，属视频本身节奏，不是失败。

## 7. 复审 P1/P2 修复

### 7.1 第 2 轮（四项 P1 + 两项 P2）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| P1-1 | A8 只读文件缓存的 `chars`/`coverage`，清空文段仍判达标 | `valid_segments()` + `effective_metrics()`，字数与覆盖率一律按有效分 P 文段复算；L2 的“有无文稿”也要求至少一段正文 | `test_a8_requires_real_segments_via_report_cli`（`report` 入口） | 4 份清空文段 → **6/10，未达标** |
| P1-2 | collect 不复核当前文稿与已发送片段；结构结论可超出已发送区间 | collect 前逐条比对证据与当前文稿（同分 P/区间/原文），不一致整份拒绝；结构块必须被已发送片段区间并集覆盖，否则丢弃并记录 | `test_collect_rejects_stale_evidence_and_drops_unsupported_structure`（`analyze --collect` 入口） | 换稿后旧证据 → L2 拒绝；无支撑结构块被丢弃 |
| P1-3 | 防还原只覆盖评论，文稿片段合并可还原全文 | `build_evidence` 对文稿做整条覆盖判定：覆盖全稿则收敛为单个 ≤40 字窗口；短片仍覆盖则跳过并计 `skipped_reconstructable` | `test_emit_jobs_collapses_reconstructable_transcript`（`analyze --emit-jobs` 入口） | 228 字/3 段 → 只发 1 个 40 字窗口；30 字短片 → 跳过 |
| P1-4 | 平台拦截/预算耗尽被吞成单条 `asr_failed`，继续跑下一条并退出 0 | `_transcribe_page` 先重新抛出 `StopSignal`/`BudgetExceeded`；CLI 记录 `stages.transcribe.stopped` 并返回 3/2 | `test_transcribe_aborts_batch_on_blocked`、`test_transcribe_aborts_batch_on_budget`（`transcribe` 入口） | 第 2 条未尝试；退出码 3/2；原因为 `blocked`/`budget_exhausted` |
| P2-1 | 续跑把 `--max-pages` 从 1 改 2 时仍判缓存 | 命中文稿时比对请求分 P，缺页只补缺失 P 再合并（`merge_transcripts`） | `test_resume_with_more_pages_backfills_p2` | 只补 P2，pages=[1,2]，字数增加 |
| P2-2 | Markdown 证据附录缺 hook | 附录在结论前输出已验证 hook | `test_report_appendix_includes_verified_hook` | 附录含 9 个 hook |

普通单条转写失败（下载失败/超时/字符过少）仍继续处理后续视频，回归 `test_transcribe_download_failure_keeps_running` 保持通过。

### 7.2 第 3 轮（三项 P1）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| P1-1 | A8 会统计未声明的分 P；覆盖率按段时长相加（重叠重复计数）；报告字数仍取缓存字段 | `valid_segments` 只认已声明且 `source!=none`、有时长的分 P；覆盖率改为**时间区间并集**/该 P 时长；报告与 acceptance.csv 的条数、字数、覆盖率统一取自同一次 `effective_metrics` | `test_a8_ignores_undeclared_pages_via_report_cli`、`test_a8_coverage_uses_interval_union_via_report_cli`、`test_a8_total_chars_recomputed_from_segments_via_report_cli` | 假 P2（2 字 P1 + 未声明 P2 220 字）→ **6/10**；重叠段并集 40% → **0/1 未达标**；清空前四条 → 字数按剩余文段复算 |
| P1-2 | 文稿清空后旧引文仍 `verified`；删除证据映射时收集器重建映射，让任务书从未发送的 E4 通过 | 收集前必须存在证据映射，**不再重建**；从 `final.md` 解析当次实际发送的 E-ID→片段，引文必须同时命中“本次发送片段”和“当前本地原句”；证据与任务书逐条比对，缺一条即拒绝 | `test_collect_rejects_claims_when_local_transcript_gone`、`test_collect_rejects_missing_evidence_and_ids_never_sent` | 清空文稿后旧引文 → `$.evidence` 拒绝、无 analysis/JSONL；删映射与夹带 E4 → 均拒绝 |
| P1-3 | 防还原只按来源分别检查，跨来源（文稿摘录 + 弹幕逐字引用）仍可拼回全文 | 改为**所有来源片段合并后**做覆盖判定：同一视频所有能拼进文稿的已发送片段区间并集若覆盖全文，全部撤掉并收敛为一个 ≤40 字窗口；短片仍覆盖则整条跳过 | `test_cross_source_cannot_rebuild_full_transcript` | 245 字/7 段：前 6 段 + 弹幕引用第 7 段 → 最终任务书不含全文，只保留 1 个 ≤40 字窗口，弹幕片段被撤 |

**同一份冻结运行副本的离线复算**（`data/_probe/recheck_run`，仅清空前四份 `segments`、保留旧 `chars/coverage`）：

- 修复前：`A8 10/10`、`13174 字`（错误）。
- 修复后：**`A8 文稿覆盖：6/10（未达标，目标 ≥7/10）`、`有文稿字符合计 8219`**；acceptance.csv 前四行 `transcript_state=metadata_only`、`transcript_chars=0`、`transcript_coverage=0.0`。
- 原冻结运行未改动：重新 `--collect` + `report` 仍为 **10/10、13174 字、0 拒绝**。

### 7.3 第 4 轮（三项 P1）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| P1-1 | 报告总览/验收表已复算，但榜单与 `summary.csv` 仍取分析文件里的旧 `transcript` 快照；P 结束后 0.5 秒才开始的文段未被裁剪丢弃 | 榜单行、总览、`acceptance.csv`、`summary.csv` 统一取当前文稿的 `effective_metrics`；文段先按分 P 时长裁剪，起点在 P 结束之后或裁剪后无有效时长的一律丢弃 | `test_report_table_and_csv_use_recomputed_transcript_metrics`、`test_a8_drops_segments_starting_after_page_end_via_report_cli` | 清空四条后榜单显示“—”、`summary.csv` 0 字/`metadata_only`；2 字 P1 + 300.5s 起的 220 字 → **6/10** |
| P1-2 | 同一时段把 `@蓝队` 改成 `@红队`（脱敏文本相同）旧引文仍 verified；把证据与结论改到同句第二次出现的 80.08–81.68s 也能通过 | 从任务书解析 `E-ID` 的 source/分 P/起止时间/文本，与证据逐条比对；还原后的引文必须出现在当前本地同分 P、同区间的原句里 | `test_collect_requires_local_original_after_redaction`、`test_collect_requires_job_anchor_match` | 两种错配均 `$.evidence` 拒绝 |
| P1-3 | 弹幕引用带前缀（“我最喜欢的这句：”+原文）时，前缀使整段匹配失败，防还原未触发 | 覆盖判定除整段命中外，再检查“某段原文出现在条目文本中”；撤稿用同一判定 | `test_prefixed_cross_source_cannot_rebuild_full_transcript` | 245 字/7 段 + 前缀弹幕 → 最终任务书不含全文、无弹幕片段、只留 1 个 ≤40 字窗口 |

**同一份冻结运行副本的离线复算**（`data/_probe/recheck_run`）：

- 只清空前四份 `segments`：总览 **6/10、8219 字**；榜单第 1 名显示“—”；`summary.csv` 与 `acceptance.csv` 都是 `metadata_only / 0 字 / 0.0` —— 四处一致。
- 原冻结运行（未清空）：重新 `--collect` + `report` 仍为 **10/10、13174 字、0 拒绝**；榜单第 1 名 `2150 字 / 100%`，`summary.csv` 为 `ok / 2150 / 0.9952`。

### 7.4 第 5 轮（Q13 终检 + 标题分隔符）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| P1 Q13-a | 标签补齐最后 6 字：标签在摘录之后写入任务书，防还原检查没看到标签 | 新增**最终任务书终检**：标题、标签、分区与各来源摘录全部组装后，用 6 字以上公共片段计算文稿覆盖率；仍可还原则撤掉所有贡献片段、只留一个 ≤40 字窗口，然后重新组装并复检 | `test_tag_cannot_complete_last_transcript_segment`（`analyze --emit-jobs`） | 216 字/7 段 + 标签末 6 字 → 最终任务书 `reconstructs_transcript=False`；**末段 6 字仍在标签里可见（属允许的元数据）**，其余摘录已缩减为一个 ≤40 字窗口，因此无法拼回全文 |
| P1 Q13-b | 弹幕用“前半句……后半句”分两处引用第 7 段，旧检查只认整段或整条命中 | 覆盖判定改为“6 字以上公共片段”，支持拆开引用；撤稿用同一判定 | `test_split_danmaku_halves_cannot_complete_last_segment`（`analyze --emit-jobs`） | 245 字/7 段 → 最终任务书不可还原，第 7 段与“……”均不可见，弹幕片段被撤 |
| P2 | 标题含 ` | ` 时收集器把标题当字段分隔符，导致 E0 文本不一致整份拒收 | `job_sent_items` 改为按“来源 | 锚点 | 文本”固定结构解析，标题文本保留原样 | `test_title_with_field_separator_survives_emit_and_collect`（`analyze --emit-jobs` + `--collect`） | 标题“测试标题 | 实测”生成、收集均通过，引文保留分隔符 |

**真实运行复核**：原冻结运行重新 `--emit-jobs` → `--collect` → `report`，证据仍 40 条 / 825 字（未触发 Q13 缩减），10 份全通过、0 拒绝，A8 **10/10、13174 字**；副本清空前四条后仍为 **6/10、8219 字**，榜单“—”、两份 CSV 均为 `metadata_only / 0 / 0.0`。

### 7.5 第 6 轮（Q13 阈值与写出条件）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| Q13-1 | 6 字阈值放过 5 字标签补齐；4 字短稿“本期结束”也未覆盖 | 覆盖判定的最小公共片段降为 **4 字**；回归用**独立的 4 字检查器**直接核对最终任务书里的可见片段，不复用生产算法 | `test_five_char_tag_and_short_script_cannot_complete_transcript`（`analyze --emit-jobs`） | 215 字/7 段 + 标签末 5 字 → 不可还原；4 字短稿 → 标签被撤，任务书不含“本期结束” |
| Q13-2 | 终检已判定可还原，缩减证据后仍写出任务书（标题本身即全文） | 终检通过才写文件：先缩减证据摘录，再缩减标签/分区；仍可还原则**跳过该条任务书**，在 `analysis/q13-skipped.json` 记录原因 | `test_job_not_written_when_title_itself_is_the_transcript`（`analyze --emit-jobs`） | 不生成 `.final.md`/`.md`；跳过记录含 BV 与原因 |

说明：5 字/6 字标签用例中，末段文字仍可在标签里看到，但其余摘录已缩减为单个 ≤40 字窗口，拼接后无法还原全文——这与“元数据可以包含少量原句、但不得补齐全文”的边界一致。

**真实运行复核**：原冻结运行重新 `--emit-jobs` → `--collect` → `report`，10 份任务书全部写出（无 Q13 跳过），证据仍 40 条 / 825 字；10 份分析 0 拒绝，A8 **10/10、13174 字**；用独立 4 字检查器核对 10 份 `.final.md`，全部 `reconstructable=False`。副本清空前四条仍为 **6/10、8219 字**，榜单“—”，两份 CSV 归零。

### 7.6 第 7 轮（重复语句、3 字补齐与本轮批次）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| Q13-重复 | 第一段也说了末段那五个字时，按位置匹配只算第一处，末段被漏判；任务书保留 6 段摘录 + 标签即可拼回全文 | 覆盖判定改为**按内容**：任务书里出现过的每个 3 字片段都标记到原稿所有对应位置，重复语句不再漏判 | `test_repeated_tail_and_three_char_tag_cannot_complete_transcript`（`analyze --emit-jobs`，独立检查器直接核对成品） | 215 字/7 段（首段重复末 5 字）+ 标签 → 不可还原 |
| Q13-三字 | 3 字标签“点发布”补齐 213 字全文，4 字阈值放行 | 最小公共片段降为 **3 字**；与“按内容覆盖”配合 | 同一回归的第二例 | 213 字/7 段 + 3 字标签 → 不可还原 |
| 批次统计 | 跳过的视频仍以旧分析计入本轮报告与 JSONL；恢复后旧跳过记录还在 | 报告/JSONL 只统计**本轮任务书覆盖**的分析（历史文件保留）；`--emit-jobs` 无跳过时清除 `analysis/q13-skipped.json` | `test_report_uses_current_batch_after_q13_skip_and_restore`（`--emit-jobs` + `report`，连续两次运行） | 首次：任务书 9 份、通过 9 份，JSONL 9 行且不含该 BV；恢复后：10 份、10 份通过，跳过记录已清除 |

**真实运行复核**：重新 `--emit-jobs`（10 份全部写出、无跳过，耗时 0.71 秒）→ `--collect`（10 份 0 拒绝）→ `report`；用独立 3 字检查器核对 10 份 `.final.md` 全部 `reconstructable=False`。A8 **10/10、13174 字**，证据仍 40 条 / 825 字。副本清空前四条仍为 **6/10、8219 字**，榜单“—”，两份 CSV 归零。

### 7.7 第 8 轮（1–2 字尾段与零任务书批次）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| Q13-短尾 | 末段只有 1–2 字、标签同字时，3 字最小片段判定不出，六段摘录 + 标签仍能拼回 211/212 字原稿 | 覆盖判定增加“**整段可见即算命中**”：任一分 P 文段的完整原文出现在任务书里（不论长度），该段全部字符计入覆盖 | `test_one_and_two_char_tails_cannot_complete_transcript`（`analyze --emit-jobs`） | 212 字 + 2 字标签“发布”、211 字 + 1 字标签“好”、213 字 + 3 字标签“点发布”三例：从成品任务书按序取摘录再接标签，**逐字不等于原稿** |
| 空批次 | 本轮 0 份任务书时，报告仍计入历史分析（任务书 0 份、通过 10 份），JSONL 导出 10 条 | 任务书目录存在但为空即视为“本轮空批次”：统计与导出只认本轮任务书，历史分析文件保留 | `test_zero_job_batch_reports_nothing_from_history`（`--limit 1` 与全量两种场景） | 两种场景均为 **任务书 0 份、通过 0 份、JSONL 0 行**，历史分析文件仍在 |

**真实运行复核**：重新 `--emit-jobs`（10 份、无跳过）→ `--collect`（10 份 0 拒绝）→ `report`；独立 3 字检查器与“整段可见”规则下 10 份均不可还原。A8 **10/10、13174 字**，证据 40 条 / 825 字。副本清空前四条仍为 **6/10、8219 字**，榜单“—”，两份 CSV 归零。

### 7.8 第 9 轮（截断/多来源补齐与旧计数过滤）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| Q13-截断 | 212 字原稿按 45/45/122 分段，第三段摘录被截到 120 字，末尾 2 字由标签补齐；211 字 + 1 字标签同理 | 新增“**文段两段可拼接**”判定：文段的最长可见前缀与最短可见后缀有交集，即视为该段可还原（覆盖 120 字截断 + 标签补齐） | `test_truncated_segment_plus_tag_cannot_complete_transcript`（`analyze --emit-jobs`） | 从成品任务书按序取摘录 + 标签拼接，**不等于** 212/211 字原稿 |
| Q13-多来源 | 216 字原稿末段“先保存再发布”，弹幕给“先保存再”、标签给“发布”，两处合起来补齐 | 同上，按文段前缀/后缀交叉判定，不要求单一来源完整 | `test_danmaku_plus_tag_cannot_complete_last_segment`（`analyze --emit-jobs`） | 摘录 + 弹幕 + 标签拼接不等于原稿，弹幕片段被撤 |
| P2 旧计数 | 旧拒收/素材不足/引文失败在下一轮空批次报告中仍显示 | 三项计数同样按本轮任务书 BV 过滤；空批次一律清零；不在冻结榜单内的即时拒收保留 | `test_zero_job_batch_reports_nothing_from_history` 增加断言 | 空批次报告 `整份拒绝 0；素材不足 0；单条引文失败 0` |

**真实运行复核**：重新 `--emit-jobs`（10 份、无跳过）→ `--collect`（10 份 0 拒绝）→ `report`；独立检查器 `bad 0`；A8 **10/10、13174 字**；副本清空前四条 **6/10、8219 字**，榜单“—”，两份 CSV 归零。

### 7.9 第 10 轮（字符充分条件与拒收计数）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| Q13-多片 | 同一文段散在三处（45/45/120 摘录 + 两个标签、或弹幕“先保存，再”+标签“发布”）时，片段级判定覆盖不到 | 改为**保守充分条件**：若最终任务书缺少原稿任意一个非空白字符，即可证明无法逐字拼回；否则撤摘录/标签，仍无法证明则跳过该条任务书。与片段数量、顺序、最小匹配长度无关 | `test_three_piece_tag_and_comma_danmaku_cannot_complete_transcript`（`analyze --emit-jobs`） | 214 字（两标签“草稿”“发布”）与 216 字（弹幕“先保存，再”+标签“发布”）两例：成品任务书均缺少原稿字符、独立核对 `False` |
| P2 拒收 | 非空批次仍会计入历史榜单外拒收：移走原始输出后新一轮拒收为 0，报告仍显示 1 | 拒收/不足/引文失败计数以本轮 `analyze_collect` 记录为准；历史拒收文件保留 | `test_collect_record_controls_reject_count_not_history`（`--collect` + `report` 两轮） | 第一轮拒收 1；移走输出重收后拒收 0，`rejected/<BV>.json` 仍在 |

**真实运行复核**：重新 `--emit-jobs`（10 份、无跳过）→ `--collect`（10 份 0 拒绝）→ `report`；A8 **10/10、13174 字**，证据 40 条 / 825 字；副本清空前四条 **6/10、8219 字**，榜单“—”，两份 CSV 归零。

### 7.10 第 11 轮（完整任务书终检与批次 ID）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| Q13-全文 | 终检在 `## 输出契约` 处截断，输出契约/JSON Schema/固定规则里的文字（如“不要 markdown **代码块**或解释文字”）没有计入；213 字原稿末段“代码块”因此漏判 | 终检改为读**完整 `.final.md`**：输出契约、Schema、固定规则全部纳入；仍无法证明不可还原则缩减或跳过 | `test_complete_final_job_including_rules_cannot_complete_transcript`（`analyze --emit-jobs`） | 213 字/7 段（末段“代码块”）→ 缩减为一条摘录，完整任务书缺少原稿字符，独立核对 `False` |
| P2 批次 | 新批次任务书生成后、执行本批收集前，报告仍沿用上一批的 1 拒收/1 不足/3 条引文失败 | 收集记录写入 `jobs_batch`；报告只在收集记录的批次 ID 等于最新任务书批次时采用，否则视为本批未收集（三项清零） | `test_report_ignores_collect_record_from_previous_batch`（`--emit-jobs` → `report` → `--collect`） | 未收集时三项为 0，历史拒收/不足文件保留；收集后仍为 0 |

**修正记录**：§7.9 曾写“缺少 89–382 个字符”，那是只统计 `## 输出契约` 之前的结果；按**完整任务书**复算为 **59–310** 个字符。终检范围修正后，冻结 Top 10 的十份任务书与修正前**逐字节一致**（SHA-256 逐个比对相同）。

### 7.11 签收后跟进（P2：换稿未收集）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| P2 换稿 | 同一视频更换文稿并重新生成任务书后、在本批 `--collect` 前运行 `report`，仍显示“通过 1 份、待处理 0”，JSONL 导出已无法在新稿中找到的旧引文 | 报告识别“任务书批次 ≠ 收集记录批次”的本批未收集状态：旧分析不计入统计、不导出，`待处理 = 任务书数`，拒收/不足/失败三项清零 | `test_report_before_recollect_hides_stale_analysis`（`--emit-jobs` → `report` → `--collect`） | 换稿未收集：**通过 0 份、待处理 1**、JSONL 0 行；收集后：通过 0、素材不足 1、单条引文失败 2，JSONL 仍 0 行 |

**说明**：本次正式报告在收集后复核（10 份任务书、10 份通过、A8 10/10），该项修复不影响签收结论；冻结运行产物未再改动。

### 7.12 签收后跟进（报告批次口径）

| 项 | 问题 | 修复 | CLI 级回归 | 实测 |
|---|---|---|---|---|
| P1 部分收集 | 两份任务书只收集一份时，报告把未被本批收集的旧分析也算“通过”，JSONL 一并导出 | 收集记录写入 `accepted_bvids`；报告只把本批实际通过的 BV 计为通过，其余记待处理 | `test_partial_collect_reports_pending_and_exports_only_collected` | 2 份任务书只交 1 份 → **通过 1 份、待处理 1**，JSONL 仅 1 条；冻结副本 10 份只交 1 份 → 通过 1、待处理 9、JSONL 1 条 |
| P2 旧格式 | 旧运行没有 `jobs_batch`：原样重出报告会丢结果，换稿重发后又会把旧分析当成本批通过；收集与重发同秒时也会误判 | 阶段摘要缺 `jobs_batch` 时优先用收集执行记录里的 `batch`；缺失时按执行顺序取该收集执行之前最近的任务书批次；再退到任务书文件与阶段摘要的写入时间比较 | `test_legacy_run_without_batch_id_keeps_collected_result`（两段断言）、`test_legacy_same_second_batch_uses_execution_order` | A6 单视频副本：原样重出 → **通过 1、待处理 0**，JSONL 1；仅换标题重发、未收集 → **通过 0、待处理 1**，JSONL 0；同秒执行链 → 通过 0、待处理 1，JSONL 0 |
| P2 多 P 覆盖 | `--strategy coverage` 只按单页时间轴定位，多 P 视频全部落在 P1；有静音尾段时还会漏掉中点分 P | 优先用 `pages[].duration_s` 累加各分 P 时间偏移，缺失时回退到文稿末段；取全局 5%/50%/90% 后再映射回原分 P 与局部时间 | `test_coverage_strategy_spreads_across_pages`、`test_coverage_strategy_uses_page_durations_with_silent_tails` | 3×100 秒分 P → 覆盖 P1/P2/P3；P1 仅前 10 秒、P2 仅 45–55 秒、P3 全程有文稿 → 选中 P1/P2(45)/P3；单 P 的 A/B 结果不变 |
| P2 结构块倒序 | 结构块 `start_s > end_s` 时审计仍算“已覆盖”，收集器会删除该块 | 审计增加结构块倒序检查，命中 `structure_reversed` 并退出 1 | `test_audit_rejects_reversed_structure` | 结构块 2.8→0.2 秒 → 审计报错、退出码 1 |
| P2 清单核对 | 清单脚本把分 P 与时间当一列解析，跳过全部候选仍成功退出 | 新增 `tools/check_checklist.py`：两列分别解析，断言 A/B 各 9 条；缺行/格式错误退出 2，核对失败退出 1 | `test_checklist_script_rejects_missing_rows_and_bad_span` | 当前清单 18/18 通过；少一行或时间分隔符错误 → 非零退出 |
| P2 清单唯一性 | A1 整行替换 A2、或 B10 改成 A10，脚本仍报 18/18 | 校验组别前缀、组内编号唯一、组内 BV 唯一，并用冻结榜单 rank 核对编号 | `test_checklist_script_rejects_duplicate_and_wrong_prefix`（自包含榜单） | 重复编号/前缀/BV/排名四种改动各自退出 2 并打印对应原因；当前清单 18/18 |
| P2 清单回归隔离 | 清单回归依赖真实 `data/runs`，移除运行数据后两项测试失败 | 测试改用临时目录内构造的最小榜单与清单，不再读取真实运行 | 两个清单测试 | 在不含真实 `data/` 的副本中 4 项相关测试通过 |
| P2 整段无文稿分 P | 某分 P 全程无文稿时，该 P 的时长未计入偏移，中段会落到错误秒数 | 偏移按所有已声明分 P 的 `duration_s` 累计；选段只在有文稿的片段里挑 | `test_coverage_keeps_offset_for_page_without_transcript` | 3×100 秒、P1 无文稿、P2 含 45–55 与 90–100 秒 → 中段选中 45–55 秒；去掉分 P 时长后旧算法会选 90–100 秒，断言可检出 |
| 默认 hybrid | 取段默认仍为 `default`，与 C 组评选结论不一致 | CLI `--strategy` 默认改为 `hybrid`；`default` / `coverage` 保留为对照 | `test_default_emit_jobs_uses_hybrid` | 不传 `--strategy` 时，开头锚点自动带相邻一句上下文（0–30 秒合并证据） |
| 长视频上限 | 30 分钟上限使 47 分钟教程 `metadata_only`，A8 只能到 9/10 | 默认 `--max-minutes` 改为 60；仍可显式传 30 限制 | `test_transcribe_default_allows_40min_video` | 40 分钟视频默认转写；试跑第 4 名 47 分钟完成 ASR（18868 字），A8 **10/10**、40201 字 |

### 7.13 第 1 名分析修正

第 1 名 `BV1624BD3A64` 的任务书只发送到 8.32 秒，原分析却给出 8.32–17.80 秒的结构结论。本轮：

- 删除该无支撑结构块，`structure` 从 2 条改为 1 条（0.0–8.32s，有 E1–E3 支撑）；
- 重新 `--collect`：10 份全通过，0 拒绝；结构校验对全部视频生效（其余 9 条结构块均在已发送区间内）。

## 8. A6 说明

本运行通过继承榜单启动，`manifest.executions` 只有 `transcribe / analyze_jobs / agent_wait / analyze_collect / report`，没有 discover 与 fetch；按现行 A6 规则显示“无法判定（缺少当前批次必要执行记录：discover、fetch）”。

- **没有修改 A6 规则，也没有补写执行记录**；冻结运行的历史 A6 仍是“无法判定”。
- 本阶段不以 A6 验收；`transcribe` 的 599.6 秒是离线素材准备，不计入 A6 的 300 秒分析链。

## 9. 回归与测试

- 全套：`python -m pytest tests -q -p no:cacheprovider` → **188 passed**（136 条首轮基线 + 52 条新增）。
- `python -m compileall bili_radar tests tools` → 通过。
- 新增回归（全部走 CLI 入口）：
  - `tests/test_v01_regressions.py`（50）：第 2 轮四项 P1 + 两项 P2（7 条），第 3 轮三项 P1（6 条），第 4 轮三项 P1（5 条），第 5 轮 Q13 两例 + 标题分隔符（3 条），第 6 轮 Q13 五字标签/短稿 + 标题即全文（2 条），第 7 轮重复语句/3 字标签 + 批次统计（2 条），第 8 轮 1–2 字尾段 + 零任务书批次（2 条），第 9 轮截断/弹幕+标签 + 旧计数（2 条），第 10 轮多片段字符条件 + 拒收计数（2 条），第 11 轮完整任务书 + 批次 ID（2 条），第 12 轮换稿未收集（1 条），第 13 轮部分收集/旧格式/审计锚点/多 P/结构倒序/清单脚本/唯一性/无文稿分 P/混合取段/合并证据/默认 hybrid/长视频上限（15 条）；
  - `tests/test_asr.py` 新增 1 条：A8 按实际文段判定（清空 `segments`、覆盖率按段长重算）。
- 既有 136 条全部通过，Phase 1/2 与 v0.1 前十轮口径未回退。

## 10. 复现

```bash
# 1) 转写（继承冻结榜单）
python -m bili_radar transcribe --source-run archive-e3e6c9e7b9 --min-interval 2.0
# 2) 任务书 / 收集 / 报告
python -m bili_radar analyze --run-dir archive-47b51ad7e1 --emit-jobs
#    Agent 写 analysis/out/<bvid>.json 后：
python -m bili_radar analyze --run-dir archive-47b51ad7e1 --collect
python -m bili_radar report  --run-dir archive-47b51ad7e1
# 3) 独立复核（只读运行目录）
python tools/spotcheck_transcripts.py data/runs/archive-47b51ad7e1
python tools/check_model_input.py     data/runs/archive-47b51ad7e1
```

## 11. 状态

- **v0.1 已按本次冻结 Top 10 签收**（2026-12-01）：A8 10/10、19 条文稿爆点 + 9 个 hook 可回查、证据 40 条 / 825 字；第 2–11 轮 P1 与三项 P2 均已关闭。
- 签收后跟进的两项报告问题（换稿未收集时报告/JSONL 仍用旧分析；部分收集与旧格式批次口径）已修复并补 CLI 回归（§7.11、§7.12），不影响签收结论。
- Phase 3 暂缓；用关键词“AI编程”做过一次完整真实任务（运行 `archive-97c2fd9e93`），记录见 [TRIAL-2026-12-01-AI编程.md](./TRIAL-2026-12-01-AI编程.md)（含输入审计、修正后的计时口径与选题对照计划）。
- 冻结运行 `archive-e3e6c9e7b9` 未做任何写入，Phase 1/2 记录继续有效；本轮只在冻结运行的**副本**上做破坏性复算。






