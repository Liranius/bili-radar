# 设计：本地 Web GUI 与研究工作流（Phase 3 / W0）

- 状态：**W0 设计已批准；W1 只读工作台已正式签收（2026-12-10，`44713a7`）；W2 文稿/证据/复核/A8-L 已正式签收（2026-12-12，`c0da79b`）；W3 任务创建与后台执行已正式签收（2026-12-13，`8a46000`）；W4 Agent 交接/报告/选题已正式签收（2026-12-14，`11b9782`）；Phase 3 本地 Web GUI 首版验收通过**
- 日期：2026-12-09
- 范围：Phase 3 首版 W1–W4 的设计基线
- 基线：M1–M4 已签收，现有 236 项测试通过
- 关键既有文档：
  - [排行榜设计](DESIGN-HOT-RANKING.md)
  - [A8-L 设计](A8-L-DESIGN.md)
  - [M4 正式验收记录](M4-ACCEPTANCE.md)
  - [v0 设计](DESIGN-v0.md)

## 1. 产品定位与目标用户

### 1.1 定位

**本地运行、浏览器访问、单用户使用的 B 站热门视频研究工作台。**

保留现有 CLI 作为自动化与可重复执行入口；Web GUI 负责把研究流程、产物浏览、证据核对和人工复核串成一个可持续使用的界面。

### 1.2 目标用户

- 主要用户：项目所有者本人；
- 使用环境：本机 Windows，浏览器访问 `127.0.0.1`；
- 不面向公网、多用户、团队协作或移动端。

### 1.3 首版目标

完成一次真实研究闭环：

1. 新建关键词或全站排行榜研究；
2. 后台发现、采集、转写；
3. 查看视频、文稿、爆点和原始证据；
4. 完成 A8-L 分类与质量复核；
5. 生成任务书，交给外部 Agent，回收并校验；
6. 浏览报告、筛选选题并导出；
7. 刷新/重启后仍能恢复任务与复核进度。

## 2. 当前 CLI 能力与真实流程

### 2.1 现有命令

| 命令                  | 作用                           | GUI 对应             |
| --------------------- | ------------------------------ | -------------------- |
| `discover`            | 关键词或排行榜发现，创建运行   | 新建研究任务         |
| `fetch`               | 详情、评论、弹幕、封面         | 采集阶段             |
| `transcribe`          | 继承冻结榜单，本地 ASR         | 转写阶段             |
| `analyze --emit-jobs` | 生成 Agent 任务书与证据        | Agent 交接           |
| `analyze --collect`   | 收集模型输出、L1/L2 校验、归档 | 分析收集             |
| `report`              | Markdown/CSV/JSONL/验收表      | 报告与导出           |
| `phase0`              | 关键词双时间窗实验             | 首版只读历史，不重建 |

### 2.2 现有真实产物

运行目录 `data/runs/<run_id>/` 已包含：

- `videos.json`、`manifest.json`、`events.jsonl`；
- `enrich/`、`audio/`、`transcripts/`、`covers/`；
- `evidence/`、`analysis/jobs/`、`analysis/out/`、`analysis/`、`rejected/`、`insufficient/`；
- `report.md`、`summary.csv`、`analysis.jsonl`、`acceptance.csv`；
- `analysis/history/`、`analysis/history.json`。

这些文件是首版 GUI 的**第一优先数据源**，不要求迁移。

### 2.3 CLI 的业务边界

- 运行目录通过 `run_id` 唯一标识；CLI 支持 `latest`，GUI **禁止**依赖 `latest`；
- 任务书、分析、复核、报告均绑定具体 `run_id`；
- 发现/采集/转写/分析收集是长任务；报告是短任务；
- 请求预算、限速、风控停止、Q13 已在 `limits.py`、`http.py`、`evidence.py`、`analyze.py` 中实现，GUI 不得绕开；
- 现有正式分析文件只由 `collect` 生成；人工复核不应改写它们，应写独立复核层。

## 3. 首版范围

### 3.1 必须支持

- 关键词研究、全站排行榜研究；
- 新建、查看、继续历史运行；
- 后台执行发现/采集/转写/生成任务书/收集/报告；
- 任务进度、阶段耗时、请求预算、风控/异常状态；
- 视频列表、详情、音频/文稿/爆点联动；
- 评论、弹幕、证据回查；
- A8-L 分类、听辨区间、质量复核、校订、进度保存；
- A8/A8-L 自动复算并在 CLI/GUI/报告/验收表同步；
- Agent 任务书生成、返回检测、收集校验、拒绝原因；
- 报告浏览、候选选题、导出。

### 3.2 首版明确不做

- 公网部署、远程访问；
- 多用户、账号、权限、云端同步；
- 内置外部 LLM API 调用、无人值守 Agent 编排；
- 多关键词批量、定时调度、趋势分析；
- 全分 P、多语言、新增字幕来源；
- 视觉/音乐/多模态分析；
- 移动端专项适配、独立桌面封装。

这些能力通过服务层和接口边界预留扩展点，但首版不实现。

## 4. 技术架构与选型

### 4.1 推荐架构

```text
┌────────────────────────────────────────────────────┐
│ Browser (Vue 3 + TS + Vite)                        │
│  /  /new  /runs/:runId  /videos/:bvid  /review ... │
└──────────────────────┬─────────────────────────────┘
                       │ REST + SSE (loopback)
┌──────────────────────▼─────────────────────────────┐
│ FastAPI (bili_radar.web)                           │
│  routers: runs/tasks/videos/reviews/metrics/...    │
│  auth: loopback + local token/origin checks        │
└───────────────┬───────────────────┬────────────────┘
                │                   │
      ┌─────────▼─────────┐   ┌─────▼──────────────┐
      │ Service Layer     │   │ SQLite Index        │
      │ discovery/fetch   │   │ runs/tasks/events/  │
      │ transcribe/analyze│   │ reviews/curation    │
      │ metrics/reports   │   └────────────────────┘
      └─────────┬─────────┘
                │
      ┌─────────▼──────────────────────────────────┐
      │ data/runs/<run_id> (只读既有产物)          │
      │ data/gui/<run_id>/ (复核/选题 overlay)     │
      │ state/ (限速、预算、缓存)                  │
      └────────────────────────────────────────────┘
                │
      ┌─────────▼─────────┐
      │ Task Worker        │
      │ 独立 Python 进程   │
      │ 执行 CLI 服务      │
      └───────────────────┘
```

### 4.2 选型

| 层   | 方案                                  | 理由                                                           |
| ---- | ------------------------------------- | -------------------------------------------------------------- |
| 前端 | Vue 3 + TypeScript + Vite             | 组件化、类型清晰、适合本地 SPA；生态成熟                       |
| 后端 | FastAPI + Pydantic                    | 现有 Python 业务复用，自动 OpenAPI，适合本地 API               |
| 后台 | Web 进程内单 worker + SQLite 心跳租约 | W3 签收确认边界；避免额外子进程运维，心跳/协调锁保证跨进程安全 |
| 进度 | SSE                                   | 单向进度足够，比 WebSocket 简单；可重连                        |
| 索引 | SQLite                                | 单用户、零运维；只做索引，不替代运行目录                       |
| 部署 | 本地 `bili-radar web`                 | 绑定 `127.0.0.1`；构建后 FastAPI 托管静态资源                  |

### 4.3 依赖策略

- 新增可选依赖组 `web`：`fastapi`、`uvicorn`、`pydantic`；
- 前端位于 `frontend/`，仓库根目录由 pnpm 管理工具、锁文件和构建，见 [工程规范与验收](engineering-standards.md)。
- 不改变现有 CLI 的 Python 依赖；未安装 web extra 时 CLI 仍可用；
- SQLite 使用标准库 `sqlite3`，不引入 ORM。

## 5. 服务层与复用/重构/新增

### 5.1 原则

CLI 与 GUI 共用同一业务函数；GUI 不复制发现、采集、分析、报告逻辑。`cli.py` 变成参数解析与输出适配层。

### 5.2 复用/重构/新增清单

| 能力          | 现实现                           | 处理                                                    |
| ------------- | -------------------------------- | ------------------------------------------------------- |
| 运行创建/读写 | `run.py`                         | 直接复用                                                |
| 发现/排行榜   | `discover.py`                    | 抽出 `services/discovery.py`，CLI/GUI 共用              |
| 采集          | `fetch.py`                       | 抽出 `services/ingest.py`                               |
| 转写          | `transcribe.py`/`asr.py`         | 抽出 `services/transcription.py`                        |
| 任务书/收集   | `analyze.py`                     | 抽出 `services/analysis.py`；保留 `emit_jobs`/`collect` |
| 报告          | `report_analysis.py`/`report.py` | 抽出 `services/reporting.py`；A8 计算抽到 metrics       |
| A8            | 当前在 `report_analysis.py`      | 新 `metrics/a8.py`，CLI/GUI 共用                        |
| A8-L          | 设计已批准、代码未实现           | 新 `metrics/a8l.py` + `services/reviews.py`             |
| 限速/预算     | `limits.py`/`http.py`            | 直接复用；worker 与 CLI 共享 state                      |
| 事件日志      | `log.py`/`events.jsonl`          | 复用；GUI 任务事件另存                                  |
| 任务调度      | 无                               | 新 `web/tasks.py`、`web/worker.py`                      |
| API/前端      | 无                               | 新增 `web/`、`frontend/`                                |

### 5.3 兼容策略

- 所有新 service 函数接受显式 `run_id`/`Run`，不默认 `latest`；
- CLI 继续支持 `latest`，内部解析后调用同一 service；
- CLI 的输出文案、退出码、产物路径保持现状；
- 新增 `a8l` 字段/文件，不改变已有 `analysis/`、`videos.json`、`manifest.json` 结构。

## 6. 前后端职责

### 6.1 后端

- 读取运行目录并构建索引；
- 执行/调度任务，维护任务状态；
- 计算 A8/A8-L，保存复核；
- 提供只读 API、SSE、导出；
- 校验所有路径、run_id、任务权限和状态；
- 不把原始音频/全文发送到浏览器之外的任何地方。

### 6.2 前端

- 纯展示与交互，不直接读文件系统；
- 通过 API 获取所有数据；
- SSE 订阅任务进度；
- 文本一律按不可信内容渲染（Vue 转义，禁止 `v-html`）；
- 所有写操作带 `run_id` 和版本检查，处理 409 冲突。

## 7. 页面信息架构、交互与原型

详细线框图见 [WEB-GUI-WIREFRAMES.md](prototypes/WEB-GUI-WIREFRAMES.md)。

### 7.1 路由

| 路由                        | 页面                  |
| --------------------------- | --------------------- |
| `/`                         | 首页/任务中心         |
| `/new`                      | 新建研究              |
| `/runs/:runId`              | 研究详情与视频列表    |
| `/runs/:runId/videos/:bvid` | 视频研究详情          |
| `/runs/:runId/review`       | 人工复核中心          |
| `/runs/:runId/report`       | 报告与选题中心        |
| `/settings`                 | 本地设置/预算（可选） |

### 7.2 关键流程

**新建研究**

1. 选择关键词/排行榜；
2. 填写范围、Top N、预算、采集/转写选项；
3. 预览运行条件与限制；
4. 创建 `run_id`，进入任务详情；
5. 发现→采集→转写按配置执行；
6. 停在 `awaiting_agent`，展示任务书入口。

**视频研究**

1. 从列表进入视频；
2. 默认展示分析摘要与文稿；
3. 点击爆点引文→定位分 P 与音频时间；
4. 点击文稿段→播放对应音频；
5. 右侧证据面板展示 E-ID、来源、原文、脱敏映射、验证状态；
6. 可加入选题/收藏。

**人工复核**

1. 打开待复核列表；
2. 先做语言分类（只听音频，不展示 ASR 成绩）；
3. 保存 L/N/M/U；
4. L/M 进入质量复核，展示文稿与疑点；
5. 标记有效语言区间、校订、判定；
6. 保存后自动重算 A8-L；
7. 返回列表，进度实时更新。

**Agent 交接**

1. 点击生成任务书；
2. 查看任务书数量和对应视频；
3. 打开任务目录/复制路径；
4. Agent 写 `analysis/out/*.json`；
5. GUI 检测返回，显示 ready/partial；
6. 点击收集校验；
7. 查看通过/拒绝/材料不足；
8. 生成报告。

### 7.3 API 契约

所有 API 前缀 `/api`，返回 JSON；错误统一：

```json
{
  "error": {
    "code": "run_not_found|invalid_parameter|conflict|budget_blocked|...",
    "message": "...",
    "details": {}
  }
}
```

| 方法 | 路径                                          | 用途                                                    |
| ---- | --------------------------------------------- | ------------------------------------------------------- |
| GET  | `/api/runs`                                   | 运行列表（分页/状态/模式筛选）                          |
| POST | `/api/runs`                                   | 新建研究（只创建运行 + queued 任务）                    |
| GET  | `/api/runs/{run_id}`                          | RunSummary + 阶段/指标                                  |
| GET  | `/api/runs/{run_id}/videos`                   | 视频列表（排序/筛选/分页）                              |
| GET  | `/api/runs/{run_id}/videos/{bvid}`            | 视频详情 + 分析 + 证据摘要                              |
| GET  | `/api/runs/{run_id}/videos/{bvid}/transcript` | 分 P 文稿/有效段                                        |
| GET  | `/api/runs/{run_id}/videos/{bvid}/evidence`   | E-ID、原文、sent_text、锚点、映射                       |
| GET  | `/api/runs/{run_id}/reviews`                  | 待复核/已完成列表                                       |
| PUT  | `/api/runs/{run_id}/reviews/language/{bvid}`  | 保存语言分类                                            |
| PUT  | `/api/runs/{run_id}/reviews/quality/{bvid}`   | 保存质量复核/校订                                       |
| POST | `/api/runs/{run_id}/reviews/import`           | 导入 M4 归档 review（仅 W2 迁移）                       |
| GET  | `/api/runs/{run_id}/metrics/a8l`              | A8/A8-L 自动复算                                        |
| POST | `/api/tasks`                                  | 创建 discover/fetch/transcribe/emit/collect/report 任务 |
| GET  | `/api/tasks/{task_id}`                        | 任务快照                                                |
| POST | `/api/tasks/{task_id}/cancel`                 | 取消                                                    |
| GET  | `/api/tasks/{task_id}/events`                 | SSE（`Last-Event-ID`）                                  |
| POST | `/api/runs/{run_id}/agent/emit-jobs`          | 生成任务书                                              |
| POST | `/api/runs/{run_id}/agent/collect`            | 收集校验                                                |
| POST | `/api/runs/{run_id}/report`                   | 生成报告                                                |
| GET  | `/api/runs/{run_id}/report`                   | 报告/导出列表                                           |
| GET  | `/api/state/limits`                           | 今日预算/拦截状态                                       |
| PUT  | `/api/runs/{run_id}/curation/{bvid}`          | 选题采用/暂存/弃用 + 备注                               |

并发写保护：

- 所有写接口要求 `If-Match: <version>`（run/review 的 `updated_at` 或 revision）；
- 版本不匹配返回 409，前端提示“数据已更新，请刷新”；
- 任务创建使用 `Idempotency-Key`；重复请求返回同一 task；
- 禁止通过 URL 传任意文件路径；导出文件只由服务端在受控目录生成并返回下载 ID。

### 7.4 页面状态

每个页面必须实现：

- loading / empty / ready / error；
- 任务运行中（阶段进度、可取消）；
- 部分失败（保留成功产物，列出失败项）；
- waiting_for_agent；
- review stale / incomplete；
- 预算耗尽/平台拦截。

## 8. 后台任务生命周期与异常恢复

### 8.1 任务模型

```json
{
  "task_id": "uuid",
  "run_id": "20261205T100532-排行榜-...",
  "type": "discover|fetch|transcribe|emit_jobs|collect|report|pipeline",
  "status": "queued|running|succeeded|failed|canceled|interrupted",
  "phase": "discover",
  "progress": 0.42,
  "params": {},
  "created_at": "...",
  "started_at": "...",
  "ended_at": "...",
  "error": null,
  "result": {}
}
```

### 8.2 状态转换

```text
queued → running → succeeded
             ├──→ failed
             ├──→ canceled
             └──→ interrupted (worker/进程异常)
interrupted → queued (用户重试) / failed (放弃)
queued → canceled（执行前取消）
```

- 同一 `run_id` 只能有一个活跃写任务；
- 全局最多一个重型任务（discover/fetch/transcribe/pipeline）；
- 读接口与报告浏览可并发；
- 提交任务时使用 `run_id + type + params_hash` 幂等键，重复点击返回已有任务；
- 运行目录创建后 UI 才跳转，避免“目录不存在”的中间态。

### 8.3 Worker 与恢复

- 首版 `bili-radar web` 采用 FastAPI 进程内单 worker（已复审确认边界）；
- task 记录写 SQLite，记录 `worker_id` 与 `heartbeat_epoch`；每 2 秒心跳；
- 启动时只把心跳超过 8 秒的 `running/canceling` 标 `interrupted`，不误伤其他存活 Web 进程；跨进程创建/恢复通过任务库协调锁串行化；
- 用户点击“恢复”时按阶段产物续跑：
  - 发现：已有 `videos.json` 则跳过；
  - 采集：已有 `enrich/` 且完整则跳过，`--force` 才重采；
  - 转写：已有有效 transcript 则跳过，失败项重试；
  - 收集/报告：可重复执行，幂等；
- 取消：阶段边界协作取消；先进入 `canceling`，worker 确认停止后 `canceled`；保留部分产物与 result，不自动回滚；
- 停止标记：`discovery/stopped.json` 仅代表当前有效停止；恢复提交期间以 `recovery-pending.json` 与 `recovery-finalizing.json` 阻止 CLI，清理完成后提交成功再解除 finalizing；清理/提交异常保留停止与保护标记；历史移入 `stopped-history` 与 manifest；
- 任务结果：`result.requests` 最终累计；`execution.requests` 阶段结束累计；取消/失败保留已完成阶段结果；
- 刷新页面：通过 `GET /tasks/{id}` + SSE `Last-Event-ID` 恢复；
- 浏览器关闭：worker 不受影响。

### 8.4 异常处理

| 异常                | 行为                                                  |
| ------------------- | ----------------------------------------------------- |
| 平台拦截/日预算耗尽 | 任务 `failed` + 原因，写 stopped 标记，后续写任务拒绝 |
| 单条采集失败        | 任务继续，记录失败样本；UI 可重试单条                 |
| ASR 单条失败        | 继续其他视频，标 metadata_only/技术原因               |
| 分析收集部分拒绝    | 任务成功但结果 `partial`，列出拒绝原因                |
| worker 崩溃         | `interrupted`，不自动重试                             |
| 磁盘写入失败        | `failed`，不改变已有正式分析                          |
| 取消                | `canceled`，保留已完成产物，UI 明示                   |

## 9. 数据目录、数据契约与兼容性

### 9.1 目录原则

- `data/runs/<run_id>/`：既有运行产物，**只读**；
- `data/gui/<run_id>/`：GUI overlay（复核、校订、选题、导出），新增，不覆盖既有文件；
- `state/gui.sqlite`：可重建索引；
- `state/` 原有预算/缓存/cookie 不变；
- 原始音频、完整文稿、评论原文不进入版本库。

### 9.2 Overlay 结构

```text
data/gui/<run_id>/
  reviews/
    language/<bvid>.json
    transcript/<bvid>.json
    events.jsonl
  curation.json
  exports/
  a8l.json
```

### 9.3 SQLite 职责

仅做索引和任务队列，不是唯一数据源：

```sql
runs(run_id PK, mode, status, updated_at, summary_json)
tasks(task_id PK, run_id, type, status, phase, params_json,
      created_at, started_at, ended_at, error, result_json, idempotency_key)
task_events(task_id, seq, ts, type, payload_json, PK(task_id,seq))
review_index(run_id, bvid, kind, revision, status, updated_at)
curation_index(run_id, bvid, status, updated_at)
```

索引可从 `data/runs` + `data/gui` 重建；删除 `state/gui.sqlite` 不丢业务数据。

### 9.4 核心 JSON 契约

**RunSummary**

```json
{
  "run_id": "20261205T100532-排行榜-...",
  "mode": "ranking|keyword",
  "query": { "source": "ranking", "rid": 0 },
  "created_at": "...",
  "snapshot_at": "...",
  "coverage": { "value": "complete", "returned": 100, "candidate_count": 93, "selected_count": 10 },
  "stages": {
    "discover": "ok",
    "fetch": "ok",
    "transcribe": "partial",
    "analyze": "awaiting_agent"
  },
  "counts": { "videos": 10, "analyses": 10, "pending": 0 },
  "metrics": {
    "a8": { "numerator": 4, "denominator": 10 },
    "a8l": { "status": "pass", "numerator": 4, "denominator": 5 }
  }
}
```

**TaskEvent**

```json
{
  "seq": 12,
  "ts": "...",
  "type": "progress",
  "payload": { "stage": "transcribe", "done": 4, "total": 10 }
}
```

**ReviewRecord（语言）**

```json
{
  "run_id": "...",
  "bvid": "...",
  "kind": "language",
  "classification": "L|N|M|U",
  "page": 1,
  "windows": [{ "label": "开头", "start_s": 0, "end_s": 30 }],
  "language_span": [3, 291],
  "basis": "文本/听辨依据",
  "reviewer": "local-user",
  "reviewed_at": "...",
  "revision": 1,
  "fingerprints": { "audio_sha256": "...", "transcript_sha256": "..." }
}
```

**ReviewRecord（质量）**

```json
{
  "kind": "transcript_quality",
  "status": "pass|fail|pending",
  "clips": [{ "start_s": 0, "end_s": 5.7, "result": "material|match|missing" }],
  "corrections": [
    { "start_s": 0, "end_s": 3.72, "asr": "...", "corrected": "...", "basis": "..." }
  ],
  "fingerprints": { "transcript_sha256": "..." },
  "revision": 1,
  "reviewed_at": "..."
}
```

**VideoDetail**

```json
{
  "video": { "bvid": "...", "rank": 3, "title": "...", "play": 3337332, "duration_s": 352 },
  "transcript": {
    "state": "ok",
    "pages": [1],
    "segments": [{ "page": 1, "start": 0.5, "end": 4.66, "text": "..." }]
  },
  "analysis": {
    "evidence_level": "transcript",
    "hook": {},
    "highlights": [],
    "structure": [],
    "scores": {},
    "review_flags": []
  },
  "evidence": [
    {
      "id": "E1",
      "source": "transcript",
      "sent_text": "...",
      "original_text": "...",
      "page": 1,
      "start_s": 0.5,
      "end_s": 4.66
    }
  ],
  "review": { "language": "L", "quality": "pass", "stale": false },
  "degraded": []
}
```

**A8LSummary**

```json
{
  "applicable": true,
  "status": "pass|fail|in_progress|sample_insufficient|no_language_samples|stale|not_applicable",
  "numerator": 4,
  "denominator": 5,
  "ratio": 0.8,
  "target": 0.7,
  "minimum_n": 5,
  "counts": { "L": 4, "M": 1, "N": 5, "U": 0 },
  "included": [{ "rank": 3, "bvid": "...", "classification": "L", "a8": true, "quality": "pass" }],
  "excluded": [{ "rank": 4, "bvid": "...", "reason": "a8_not_met" }],
  "denominator_detail": [{ "rank": 3, "bvid": "...", "in_numerator": true }],
  "numerator_detail": [{ "rank": 3, "bvid": "...", "in_numerator": true }],
  "excluded_detail": [{ "rank": 4, "bvid": "...", "reason": "a8_not_met" }],
  "reasons": []
}
```

### 9.5 兼容性

- 旧运行无需迁移；索引扫描 `manifest.json`/`videos.json` 即接入；
- 缺失 `analysis/out`、review overlay、音频时页面降级，不阻塞只读浏览；
- M4 归档的 `M4-P1-review.json`/`M4-A8-L-recalculation.json` 通过导入器转成 review overlay，作为 W2 验收夹具；
- 不修改既有正式分析；复核和校订仅新增 overlay。

## 10. A8-L 工程化与人工复核

### 10.1 计算模块

新增 `bili_radar/metrics/a8.py` 与 `metrics/a8l.py`：

- A8：复用现有有效文稿/覆盖率逻辑；
- A8-L：读取 review overlay，按正式分类规则计算；
- 输出 `A8LSummary`：
  - `status`: `not_applicable|unreviewed|in_progress|sample_insufficient|pass|fail|stale`
  - `numerator`, `denominator`, `ratio`, `minimum_n`, `target`
  - `counts`: L/N/M/U
  - `included`: 旧字段，分子明细（兼容保留）
  - `excluded`: 旧字段，未计入分子的全部明细（兼容保留）
  - `denominator_detail`: 进入分母的全部 L/M 样本
  - `numerator_detail`: 满足正式 A8、质量门禁及复核有效性的分子样本
  - `excluded_detail`: 未进入分子的样本及具体原因（含 N/U、A8 未达标、质量未通过）
  - `reasons`: 未达标/待复核原因
- 非排行榜运行：`status=not_applicable`，不显示为失败。

### 10.2 复核流程

1. **语言分类**：仅展示标题、封面、音频、已有元数据；**不展示 ASR 字数/覆盖率/A8 状态**，避免反向影响分类；
2. 自动生成抽听窗口：开头 0–30s、中段 40–60%、结尾 30s；短视频按实际时长裁剪；窗口可手动调整并记录；
3. 保存 L/N/M/U + 依据 + 语言区间；
4. **质量复核**（仅 L/M）：展示文稿、时间戳、原始/校订对照、疑似 ASR 风险；标记 pass/fail/pending；
5. 保存后重算 A8-L；UI 显示分子/分母/缺口，而不是只给“通过/不通过”。

### 10.3 边界规则

- U 不进入分母；U 存在时状态 `in_progress`；
- 分母 0：`no_language_samples`，不判定；
- 分母 <5：`sample_insufficient`，不判定；
- L/M 技术失败：保留分母，分子不计；
- 质量 pending/fail：分母保留，分子不计；
- 第一次复核与修订：追加 revision，不覆盖；当前指针指向最新；
- 指纹失效（音频/文稿变化）：旧复核标 `stale`，保留历史；重新复核前不计分子；L/M 仍保留分母；
- 非全站排行榜：A8-L `not_applicable`，正式 A8 照常展示。

### 10.4 M4 复现

W2 验收必须用 M4 冻结运行 + 归档 review 导入，复现：

- A8 4/10；
- A8-L 4/5=80%；
- L=4、M=1、N=5、U=0；
- 第 4 名 179 字留在分母、不计分子；
- 第 8 名两处人工校订可回查；
- CLI/GUI/报告/验收表读数一致。

## 11. Agent 分析交接

### 11.1 首版流程

1. GUI 调 `emit_jobs`（后台短任务）；
2. 显示任务书列表：生成数量、每视频 E-ID 数/字符预算、Q13 跳过；
3. “打开任务目录”由后端返回受控绝对路径/复制文本；
4. 轮询/手动刷新 `analysis/out` 检测：未返回、部分返回、全部返回；
5. “收集校验”调 `collect`；
6. 展示通过、拒绝、材料不足、失败引文；可打开拒绝 JSON；
7. “生成报告”调 report service；
8. 原始输出与正式分析分开展示，禁止直接编辑正式分析。

### 11.2 状态

`jobs_missing → jobs_ready → awaiting_agent → partial_return → collect_ready → collecting → collected|partial_rejected|failed`

- `analysis/out` 是外部 Agent 的输入区；
- 收集前不覆盖旧正式分析；collect 内部现有归档契约不变；
- 支持重新生成任务书（需确认会归档/替换旧任务书）；
- 首版不调用模型，不要求 API Key。

### 11.3 后续扩展

`AgentRunner` 接口预留：输入 job 路径、输出 `analysis/out`、状态回调；W5 再实现内置调用/重试。

## 12. 安全、隐私、Q13 与预算

- 默认绑定 `127.0.0.1`；拒绝非 loopback Host/Origin；
- 启动生成随机本地 token，写入 `state/web-token`，页面通过同源 cookie/启动注入；
- 所有 `/api` 校验 token + Origin；SSE 使用同源 cookie；
- `run_id` 白名单正则，解析后必须位于 `data/runs` 下；不提供任意文件路径参数；
- 不提供 shell 执行接口；打开目录只使用受控路径；
- Vue 默认转义；禁止 `v-html`；Markdown 用白名单 sanitizer；CSP 禁止 inline script；
- 评论、标题、弹幕、模型输出全部按不可信文本处理；
- Q13/脱敏/证据预算继续在 Python 服务层执行，GUI 不接触完整原文外发；
- 请求预算/限速/风控与 CLI 共用 `state/limits.json`，GUI 只读展示与触发任务，不直接改 budget；
- 音频/文稿/评论原文只在本地；导出不包含未脱敏外发内容；
- 破坏性操作（force 重采、覆盖报告、取消）需要明确确认；默认不覆盖。

## 13. 分阶段实施计划与验收

### W0（本轮）

- 交付：本设计、线框图、API/数据契约、任务状态、A8-L 契约、W1–W4 计划、风险/决策清单；
- 验收：复审通过；不修改业务代码/运行产物。

### W1：只读工作台

- FastAPI 骨架、SQLite 索引、静态前端、运行列表/详情/视频列表/报告浏览；
- 不用新建任务；历史运行可直接打开；
- 验收：M4 运行 10 条、A1–A4/A8 读数一致；旧格式运行可读；空/缺产物降级；无写操作。

### W2：文稿/证据/A8-L 复核（正式签收 2026-12-12，`c0da79b`）

- 音频播放、文稿时间戳、爆点/证据联动；
- 复核中心、语言分类、质量复核、校订、overlay；
- A8-L 计算与 M4 复现；
- 验收：M4 A8-L 4/5、L/M/N/U 分类、第 8 名校订、指纹失效规则；CLI/GUI 一致。
- 实现：`bili_radar/reviews.py`、`review_import.py`、`metrics/a8.py`、`metrics/a8l.py`；
- API：`/transcript`、`/evidence`、`/audio`、`/reviews/*`、`/metrics/a8l`；
- overlay：`data/gui/<run_id>/reviews/`，运行目录只读。

### W3：任务创建与后台执行（已正式签收，2026-12-13，`8a46000`）

- 新建研究、discover/fetch/transcribe 任务、SSE、取消/恢复、预算/风控；
- 冻结榜单跳过恢复发现；空参数不覆盖正式榜单；合法空榜跳过采集；
- 验收：GUI 新建关键词/排行榜运行；刷新不中断；重复点击幂等；预算耗尽/拦截失败状态；CLI 可继续操作。
- 实现：`bili_radar/web/tasks.py`、`POST /api/runs`、`/api/tasks/*`、`/api/state/limits`；
- 任务持久化：`state/tasks.sqlite`；状态 `queued/running/succeeded/failed/canceled/interrupted`；
- 流水线复用 `discover`/`discover_ranking`、`fetch_run`、`transcribe_run`；
- 前端 Dashboard 新建任务、SSE 进度、取消/恢复、刷新恢复；
- 任务取消经历 `canceling`，阶段边界确认后才 `canceled`；
- 排行榜独立快照、manifest stages/executions、任务 result 与 CLI 契约对齐。

### W4：Agent 交接/报告/选题（已正式签收，2026-12-14，`11b9782`）

- emit/collect/report、拒绝查看、报告、选题、导出；
- 验收：完整闭环；部分拒绝可重试；M4 与 AI编程运行可打开；导出与 CLI 一致。

### 测试

- 后端：unit + API contract + SQLite rebuild + review invalidation；
- 前端：Vitest 组件/状态；Playwright 关键流程；
- E2E：W1/W2 用现有运行副本；W3 用 mock/离线客户端，不强制真实网络；W4 用模拟 Agent 输出；
- 保留既有回归。CI 运行可复现的离线用例，依赖本地私有归档的用例在本机单独复验。
- 安全回归：路径穿越、Host/Origin、token、XSS、并发写、取消/崩溃恢复。

### 签收边界

每阶段独立复审；W0 仅设计签收；W1 只读；W2 不写运行目录；W3 才允许新建运行；W4 完成后首版签收。

## 14. 风险与工作量

| 风险                             | 影响           | 缓解                                                |
| -------------------------------- | -------------- | --------------------------------------------------- |
| 现有 CLI 逻辑与 service 抽取耦合 | 回归风险       | 先只读 W1，逐函数抽取，保持 CLI 快照测试            |
| A8-L 复核状态复杂                | 指标不一致     | 单一 metrics 模块 + overlay revision + M4 夹具      |
| 浏览器音频格式                   | 部分文件不能播 | 优先 m4a 直接播放；失败显示下载/本地打开；W2 不转码 |
| Windows 子进程/取消              | 任务悬挂       | 心跳、进程组、启动恢复、明确 interrupted            |
| SQLite 索引漂移                  | 页面显示旧数据 | 索引可重建；写操作以文件为准，重建按钮              |
| SSE 断线                         | 进度丢失       | 持久事件 + Last-Event-ID + 快照轮询                 |
| 复核指纹失效                     | 历史结论误用   | audio/transcript sha 校验 + stale                   |
| 前端原型与真实数据偏差           | 返工           | W1 用真实运行夹具先验证                             |

估算（人日，单开发）：

| 阶段               |  估算 |
| ------------------ | ----: |
| W0 设计/原型       |   3–4 |
| W1 只读工作台      |   5–6 |
| W2 文稿/复核/A8-L  |   7–9 |
| W3 任务/后台/恢复  |   6–8 |
| W4 Agent/报告/选题 |   5–6 |
| 合计               | 26–33 |

## 15. 待确认决策

以下为真正影响范围/体验/隐私/长期架构的决策，推荐默认值：

1. **本地鉴权**：推荐 loopback + 随机本地 token + Origin/Host 校验，不做账号体系。
   - 取舍：更安全；多一个启动 token 传递步骤。
2. **复核数据位置**：推荐 `data/gui/<run_id>/reviews/` overlay，运行目录只读；不写入冻结 run。
   - 取舍：绝对保护既有产物；备份需同时备份 overlay。
3. **SQLite 定位**：推荐只做可重建索引/任务队列，不作为业务真源。
   - 取舍：删除索引不丢数据；查询需重建。
4. **前端方案**：推荐 Vue 3 + TS + Vite；不采用服务端模板。
   - 取舍：构建链更重；交互/测试更好。
5. **A8-L 适用范围**：仅全站排行榜；关键词运行显示 `not_applicable`。
   - 取舍：避免把新指标误用到未批准场景。
6. **首版任务并发**：全局一个重型任务；单 run 一个写任务。
   - 取舍：实现简单、可预测；批量任务后续再加。
7. **M4 复核导入**：W2 提供一次性导入器，把归档 JSON 转 overlay；不修改原 JSON。
   - 取舍：可复现签收；导入器需维护映射。
8. **原型形式**：本轮采用可评审线框图（`docs/prototypes/WEB-GUI-WIREFRAMES.md`），W1 再做真实页面。
   - 取舍：设计评审快；交互细节在 W1 视觉验收。

## 16. W1 实施与验收（本轮）

W1 只读工作台已实现，范围严格限制为历史运行浏览，不创建新任务、不写运行目录、不接入 A8-L 复核写回。

### 16.1 已实现

- `bili_radar/web/index.py`：运行扫描、SQLite 索引、可重建；
- `bili_radar/web/read.py`：只读 run/video/report 视图、预算只读快照、跨运行读锁；
- `bili_radar/web/app.py`：FastAPI、本地 token、Host/Origin、API、静态资源；
- `bili_radar/web/static/`：Vue 构建产物（无需 Node 即可启动）；
- `frontend/`：Vue 3 + TypeScript + Vite 源与 Playwright 浏览器冒烟脚本；
- `bili-radar web`：本地启动入口；
- `report_analysis.load_run_readonly()` / `restore_known_names(persist=False)`：只读统计不写回；
- `limits.read_limit_snapshot()`：预算只读，不重置日期、不创建文件。

### 16.2 P1 修复契约

**P1-1 只读与隔离**

- 统计统一走 `load_run_readonly()`，`restore_known_names(persist=False)`，缺映射仅内存恢复；
- `build_stats(persist_redactions=False)` 不写 `evidence/redaction_map.json`；
- `read_limit_snapshot()` 只读 `state/limits.json`，跨日不重置；
- Web 读取使用进程内 `_READ_LOCK` 串行化全局脱敏上下文；每次读取前按 run 恢复映射，不把上一运行映射带入下一运行；
- 允许写入仅限 `state/gui.sqlite`、`state/web-token`；不写 `data/runs`。

**P1-2 有效分析批次与报告有效性**

GUI 的 run summary、video list、video detail 全部复用 `report_analysis._load()` 的批次规则：

- 当前任务书 BV 集合；
- `analyze_collect.accepted_bvids`；
- `jobs_batch`/执行历史；
- 新任务书未收集时旧分析清零；
- 部分收集显示 accepted/待处理；
- 旧格式无批次时按报告逻辑回退。
- 报告/验收表另用 `artifact_status()`：空任务书、未收集、collect 晚于产物、新任务书晚于产物均 409；只有当前批次可展示/导出。

**P1-1b 产物绑定**

- 新增 `bili_radar/artifacts.py`：CLI 生成 report/acceptance 时写 `analysis/artifact-validity.json`；
- 每个产物独立记录 batch_id、accepted_bvids、分析文件指纹、产物 SHA-256；
- GUI 优先按内容/批次校验，旧格式无绑定记录才回退 mtime；
- report 与 acceptance 独立生成、独立判定；
- 旧格式无绑定记录时，核对任务书实际数量、`accepted_bvids` 覆盖、collect 批次及执行记录；
- 缺少 `accepted_bvids` 时，从报告“逐条卡片”与验收 CSV 的 `analysis=true` 行回查接受 BV，与当前有效分析集合比较；不一致或无法回查时判为过期（`cannot_verify_batch`），正常历史运行保持兼容。

**P1-2b A3 与 schema**

- A3 使用 `a3_valid / a3_total`（accepted），不是 videos 分母；
- 视频列表三态：`not_analyzed / valid / invalid`，`schema_valid` 来自正式 schema 校验；
- `VideoView`/`RunView`/`ReportView` watch 路由参数，清空旧对象并丢弃过期响应；
- `web/safe.py` 在解析 `videos.json`、manifest、transcripts、evidence、analysis、enrich、拒收记录及封面/报告/验收表后确认仍在 run 根目录；junction/符号链接越界返回 403。

**P2**

- 关键词运行展示候选/入选/平台截断；
- A8-L 仅全站 `rid=0` 显示 W2 接入；关键词/分区显示不适用；
- CSP、Origin:null 拒绝、安全回归补齐。

### 16.3 W1 验收映射

| 编号   | 实现/证据                                                                                            |
| ------ | ---------------------------------------------------------------------------------------------------- |
| W1-A1  | `pip install -e '\.[web]'` 后 `bili-radar web`；未安装 web extra 时 CLI 原命令不受影响               |
| W1-A2  | M4 API 返回 100/93/10，rank 1–10 保持                                                                |
| W1-A3  | AI编程：partial、候选 18、入选 10、平台截断                                                          |
| W1-A4  | M4 A1–A4 10/10、A8 4/10；AI编程 A2 9/10、A8 10/10                                                    |
| W1-A5  | 源运行文件哈希/修改时间前后一致；缺映射不写回                                                        |
| W1-A6  | 新/旧/混合格式统一校验；缺 accepted_bvids 时从报告卡片与验收 CSV 回查；三份真实 AI工具旧归档复验通过 |
| W1-A7  | 旧运行/空运行/缺产物降级（`test_empty_run_degrades` 等）                                             |
| W1-A8  | 两个运行交替/并发读取，返回各自 run_id；读锁串行化脱敏上下文                                         |
| W1-A9  | 删除 `state/gui.sqlite` 后重建索引读数正确                                                           |
| W1-A10 | 运行目录/关键目录 junction、非法 BV/动态路径、401/403/404、CSP/Origin 校验                           |
| W1-A11 | Playwright：首页→运行→视频→文稿→报告→刷新；视频/运行/报告切换、前进后退、快速切换                    |
| W1-A12 | 全套 261 passed、1 skipped；compileall/TS/Vite/Playwright 通过                                       |

### 16.4 W1 已知边界

- 音频播放、文稿点击定位、复核中心、A8-L 计算属于 W2，不在 W1；
- A8-L 在 UI 明确显示“W2 接入”，不显示为 0 或未达标；
- 新建研究、后台任务、Agent 交接、报告生成/导出属于 W3–W4；
- W1 不写任何运行目录，不修改正式分析/报告/验收归档。

### 16.5 启动与截图

- 安装/启动见 [WEB-GUI-W1.md](WEB-GUI-W1.md)；
工作台归档截图仅保存在本机。

## 17. 参考

- [WEB-GUI-WIREFRAMES.md](prototypes/WEB-GUI-WIREFRAMES.md)
- [A8-L-DESIGN.md](A8-L-DESIGN.md)
- [M4-ACCEPTANCE.md](M4-ACCEPTANCE.md)
- [DESIGN-HOT-RANKING.md](DESIGN-HOT-RANKING.md)
