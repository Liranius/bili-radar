# 设计：排行榜发现（无关键词）

- 状态：已完成，M1–M4 已正式签收。最终验收日期为 2026-12-06。
- 日期：2026-12-04
- M1 实测：[M1-RANKING-PROBE.md](./M1-RANKING-PROBE.md)
- 关联：v0.1 已签收；本增量只加热榜发现，不改关键词模式业务口径，不放宽 Q13
- 目标版本：v0.1.x 增补

## 1. 背景

现有 `discover` 必须带关键词。实际研究中经常先问“现在什么题材热”，再决定关键词；需要一个无关键词入口。

M1 已验证：`ranking/v2` 可匿名访问；全站 rid=0 返回 100 条，rid=4（游戏）返回 96 条且分区筛选生效，无效 rid=999999 返回 `-400`。响应含 `data.note`：“根据稿件内容质量、近期的数据综合展示，动态更新”，没有日期、时间窗或榜单类型字段。

因此本设计统一称“**排行榜快照**”，不称“日榜”，不把快照解释为全站热门的完整覆盖。

**M1 时效性结论**：全站 100 条发布时间为 0.3–5.0 天，两次快照一致；游戏分区 96 条全部约 611–616 天前，短时间复查未变化，存在陈旧/冻结风险。因此：

- 全站排行版正常开发与验收；
- 分区排行版同步实现，但在更长时间跨度的时效性验证通过前，**不正式签收其“当前热门发现”能力**；
- 不通过发布时间过滤掩盖问题，也不自动切换 `popular`。

## 2. 目标与非目标

### 2.1 目标

| 编号 | 目标 |
|---|---|
| G1 | 不输入关键词，拉取全站排行榜快照，产出 10 条候选 |
| G2 | 默认 `rid=0` 全站；支持指定分区 `rid` |
| G3 | 保留平台原始名次，不按播放量重排 |
| G4 | **最大程度复用**现有采集/转录/任务书/分析/报告链路；允许为无关键词证据提取增加必要的兼容处理 |
| G5 | 报告标注“排行榜快照”及统计分母，不把单次快照说成趋势 |

### 2.2 非目标

- 不做日榜/24 小时榜的推断；除非未来取得平台明确定义。
- 不做趋势、涨幅、多日差分。
- 不做自动题材聚类；第一期只保留分区分布与已有分析统计，暂缓标签/标题高频词。
- 不支持 `popular` 热门流；第一期只做 `ranking/v2`，失败不自动降级。
- 不扩大到多关键词批量、定时任务、Skill 封装。
- 不改变关键词模式的时间窗、排序、过滤、报告口径。

## 3. 数据源与榜单语义

### 3.1 接口

```text
GET /x/web-interface/ranking/v2
  rid=<分区 id，0=全站>
  type=all
```

- 单次返回整页；不翻页。
- 一次快照条数不固定（M1：全站 100、游戏 96）。
- 分区筛选由 `rid` 控制；无效 rid 返回 `-400`。

### 3.2 字段映射

| 平台字段 | 本地字段 | 说明 |
|---|---|---|
| `bvid` | `bvid` | 主键 |
| `aid` | `aid` | 可选 |
| `cid` | `cid` | 记录备用；分 P 仍以 `fetch` 详情为准 |
| `title` | `title` | 去 HTML 标签 |
| `desc` | `description` | 简介 |
| `owner.name` / `owner.mid` | `author` / `mid` | 仅本地保存；报告/日志不展示昵称 |
| `duration` | `duration_s` | 秒 |
| `pubdate` | `pubdate` / `pubdate_iso` | 时间戳与本地时间 |
| `stat.view` | `play` | 播放 |
| `stat.like` | `like` | 点赞 |
| `stat.coin` | `coin` | 投币 |
| `stat.favorite` | `favorite` | 收藏 |
| `stat.share` | `share` | 分享 |
| `stat.reply` | `reply` | 评论 |
| `stat.danmaku` | `danmaku` | 弹幕 |
| `tname` | `partition` | **视频自身分区**，不是榜单分区名 |
| `pic` | `cover_url` | 补 `https:` |
| 列表位置 | `rank` | 平台名次（1 起），保序 |

### 3.3 排序、过滤、去重、截断

顺序固定，并写入 `filter_rules=ranking-v1`：

1. 取平台返回列表（`returned`）；
2. 归一化；
3. 过滤：时长 <30 秒、标题命中广告/直播回放/带货 → `rejected`；
4. 按 `bvid` 去重：保留第一次出现，重复计入 `duplicates`；
5. 得到合格候选（`candidate_count`）；
6. 按 `limit` 截断（`selected_count`）。

约束：

- **不启用**关键词模式的点赞率过滤；
- **不做**发布时间过滤；
- `rank` 始终是平台原始位置；过滤掉 B 后，后续条目的名次不重排（例如 A=1、C=4 仍为 1、4）；
- 不按播放量重排。

## 4. 完整性契约

`coverage` 必须分别记录，禁止假设返回 100 或入选 10：

| 字段 | 含义 |
|---|---|
| `mode` | `ranking` |
| `value` | `complete` / `partial` / `empty` |
| `returned` | 平台本次返回条数 |
| `candidate_count` | 过滤、去重后的合格候选数 |
| `rejected` | 各过滤原因计数 |
| `duplicates` | 重复 bvid 次数 |
| `selected_count` | 最终入选数（≤ limit） |
| `snapshot_at` | 抓取时间 |
| `stop_reason` | `snapshot_fetched` / `limit_reached` / `empty` / 失败原因 |
| `filter_rules` | `ranking-v1` |

语义：

- `complete` 仅表示**本次快照完整取得并处理**，不等于全站热门内容完整覆盖；
- `selected_count < candidate_count` 是正常截断，不是 partial；
- `returned=0` 记为 `empty`，不是失败；
- 请求/结构异常不得写 `complete`。

## 5. CLI 契约

### 5.1 命令

```bash
bili-radar discover --hot --limit 10
bili-radar discover --hot --partition 4 --limit 10
bili-radar discover --keyword "AI编程" --days 30 --limit 10   # 原行为
```

| 参数 | 模式 | 默认 | 说明 |
|---|---|---|---|
| `--hot` | 榜单 | 关 | 启用排行榜发现 |
| `--partition` | 榜单 | `0` | 分区 rid；0 全站 |
| `--limit` | 通用 | `10` | 榜单模式必须 `1 ≤ limit ≤ 10` |
| `--keyword` | 关键词 | 省略时 `AI工具` | 榜单模式显式传入 → 报错 |
| `--days` | 关键词 | `30` | 榜单模式显式传入 → 报错 |
| `--pages` / `--page-size` / `--exhaustive` | 关键词 | 3 / 20 / 关 | 榜单模式显式传入 → 报错 |
| `--order` | — | 未对外开放 | 文档不得声称支持 |

实现注意：为区分“未传”和“显式传默认值”，参数默认设为 `None`，在关键词分支再填 `AI工具/30/3/20`；帮助文本仍展示有效默认。

### 5.2 兼容与互斥

- 无参数 `discover` 仍等价于 `--keyword AI工具`。
- `--hot` 与任一关键词专用参数同时出现：**退出码 2**，明确报错，不静默忽略。
- 历史运行缺少 `query.source`：按关键词模式处理。
- `phase0` 不进入榜单分支，行为不变。
- 运行目录：`<时间>-排行榜-<hash>`；分区时 `<时间>-排行榜-分区<rid>-<hash>`。

## 6. 数据契约

```json
{
  "query": {
    "source": "ranking",
    "keyword": "",
    "rid": 0,
    "partition_name": null,
    "snapshot_id": "sha256:...",
    "snapshot_at": "2026-12-04T18:40:00+0800",
    "limit": 10,
    "filter_rules": "ranking-v1"
  },
  "ranking": {
    "sort": "platform_rank",
    "snapshot": true,
    "note": "根据稿件内容质量、近期的数据综合展示，动态更新"
  },
  "coverage": {
    "mode": "ranking",
    "value": "complete",
    "returned": 100,
    "candidate_count": 94,
    "rejected": {"duration_min": 4, "title_excluded": 2},
    "duplicates": 0,
    "selected_count": 10,
    "snapshot_at": "2026-12-04T18:40:00+0800",
    "stop_reason": "limit_reached",
    "filter_rules": "ranking-v1"
  },
  "videos": []
}
```

分区名规则：

- `query.rid` 必存；
- `query.partition_name` 仅在可靠来源时填写；**不得**用第一条视频的 `tname` 推断；
- 无可靠名称时报告显示 `rid=<rid>`；
- 每条视频的 `partition` 保存自己的 `tname`。

## 7. 证据与报告边界（无关键词）

### 7.1 当前限制

既有证据提取依赖关键词命中：同一条有标题、简介、评论但没有文稿/弹幕的视频，有关键词时能取标题、简介、评论；空关键词时只剩标题。

### 7.2 第一期规则

榜单模式（关键词为空）允许的证据来源：

- 标题（必有）；
- 文稿片段（有 ASR 时，沿用 hybrid 取段）；
- 弹幕峰值样本（有弹幕时，按峰值时间均匀取，不依赖关键词）。

第一期**不使用**简介和评论摘录；若后续增加，必须重新做 Q13 验证并补回归。

边界：

- 只有标题、没有文稿/弹幕 → `evidence_level=metadata_only`，不得出现文稿结论；
- 不允许仅凭标题推断视频内容；
- 材料不足时如实标记 `insufficient` / `metadata_only`，不补写；
- 脱敏映射随证据落盘（`redactions`），独立进程 collect 按映射复现脱敏文本，不依赖内存全局状态；
- 任务书/证据生成时登记本次冻结榜单的**全部**作者昵称，避免视频 A 正文泄露视频 B 的昵称；
- 单字昵称在 `@昵称`、`UP主：昵称`、`作者：昵称` 等明确身份语境下脱敏；普通裸字不替换，证据写入明确 warning，不静默放行；
- 引文校验两步：① 先用脱敏后的 `sent_text` 校验模型引文命中；② 将命中片段逆映射为原文，再与本地原稿的分 P/时间区间比对；报告与 JSONL 使用脱敏文本；
- 跨段文稿：生成与回查都先按分 P/时间顺序拼回同一合并原文，再整体应用脱敏映射，不能逐段脱敏后拼接；
- 部分引文展示：按证据 `original_text` 定位引文区间，只替换与该区间相交的昵称/URL 出现位置；即使引文不含 `UP主：` 前缀，占位符也能正确回显为脱敏文本；
- 重复子串：collect 在 `provenance.display_quotes` 保存每条结论/Hook 的 `quote`、实际命中 `display_quote`、`sent_span` 与 `match`；报告/JSONL 直接使用本次命中结果，不再从原文重新 `find()` 定位；旧分析缺少该字段且引文重复时保守显示 `[引文]`；
- 归一化匹配：忽略空白/标点后，把引文首尾自带的标点补回命中区间，保证 `[UP短1]` 等占位符不被截断；`original_text` 缺失/为空或无法逆映射回本地原文的引文一律不标记 `verified`，标题、评论、弹幕、文稿统一执行；
- A3 隔离：正式分析对象不被注入展示字段；`display_quotes` 只在报告渲染和 JSONL 导出时使用，导出后移除辅助字段；
- Q13 既有约束不变：≤8 条/视频、≤40 条/次、≤4000 字、单条 ≤120 字、完整任务书终检。

## 8. 异常处理与预算

| 情况 | 触发 | 行为 | 退出码 | 产物 |
|---|---|---|---|---|
| 平台拦截 | `BlockedStop`（412/429/-412/-352 重试耗尽） | 中止整条命令 | 3 | 写 `discovery/stopped.json`，不写 `videos.json`；状态 stopped |
| 日预算耗尽 | `DailyBudgetExceeded` | 中止 | 3 | 同上，reason `daily_budget` |
| 单次运行预算 | `BudgetExceeded`（`--max-requests`） | 中止 | 2 | 不写有效榜单；提示下次续跑 |
| 普通网络失败 | `ApiError` 非拦截、重试耗尽 | 中止 | 2 | 写 stopped 标记，不写 `videos.json` |
| 响应结构异常 | 缺 `data.list`/类型错误 | 中止 | 2 | 同上，reason `response_invalid` |
| 无效分区 | `-400` | 参数错误 | 2 | 不重试、不降级 |
| 合法空榜 | 返回 0 条 | 成功 | 0 | `videos=[]`，`coverage.value=empty`；下游按 0 样本处理 |

约束：

- 失败运行不得被后续命令当作有效榜单；`fetch` 等命令发现缺少 `videos.json` 或 `status=stopped` 时明确报错。
- **不自动切换**到 `popular` 或其他数据源。
- 请求计数分两个口径：
  - **榜单业务请求**（ranking/v2 调用次数）；
  - **实际请求总数**（含 bootstrap、finger、重试），报告与日志都记录。

## 9. 报告

头部按 `query.source` 分支：

```text
榜单：全站排行榜快照（rid=0）· 快照 2026-12-04 18:40 · 平台顺序
返回 100 条 → 合格候选 94 → 入选 10 → 有效分析 10
```

第一期报告内容：

- 分区分布（分母：入选数；另列返回数/候选数）；
- 已有分析统计（证据等级、来源分布、A 系列指标）；
- 逐条卡片保留平台名次；名次跳号时表述为“平台排行榜快照中筛选入选的 N 条”，不称“平台前 N 名”；
- 不展示 UP 昵称；如需标识用 `UP#<短哈希>` 或省略；
- 分区榜固定展示“时效性待验证”警告；
- 展示“榜单业务请求 / 实际总请求（含初始化、重试）”两个口径；
- 空样本时 A4、A8 均显示“无样本，无法判定”；
- **暂缓**标签统计和标题高频词（无可靠标签源与分词规则）；
- 文末固定说明：排行榜快照，不代表全站完整覆盖或趋势。

分布均写明分母：`returned` / `candidate_count` / `selected_count` / `analyzed_count`。

## 10. 快照与历史可复现

补充实现契约：

- `ranking_hash` 只由“候选 BV + 名次”计算，用于识别榜单成员/顺序变化；
- `snapshot_id` 还包含来源、rid、采集时间和统计摘要（播放/点赞等），用于唯一标识一次采集；
- 独立快照文件记录完整 `snapshot_id`、`returned`、`candidate_count`、`filter_rules`；
- manifest 的 `discover` 阶段记录 `snapshot_id`、`filter_rules`、`business_requests`（榜单业务请求）与 `requests`（含初始化/重试的实际总数）；
- 重分析归档：collect 在删除旧正式分析前按原始字节写入 `analysis/history/<安全批次>/<bvid>-<sha12>.json`，记录 `old_sha256`；同批次按 `collect_version` 区分多次收集；新分析 provenance 写 `batch`、`collect_version` 与 `reanalyzed_from`，`analysis/history.json` 记录 `outcome=accepted/rejected/insufficient`；归档目录不会被当前报告/导出扫描。

每次榜单发现写入：

- `discovery/ranking-<rid>-<snapshot>.json`：
  - 接口、rid、抓取时间、`note`、`returned`、过滤规则版本；
  - `items`：`bvid`、`rank`、`tname`、`duration`、`pubdate`、`stat`（不含昵称）；
  - `ranking_hash`（bvid+rank 的 SHA-256，识别成员/顺序变化）；
- `snapshot_id`（来源、rid、采集时间与统计摘要的 SHA-256，唯一标识一次采集）。
- `videos.json` 记录 `snapshot_id`、原始 `rank`、入选 BV 列表；
- `manifest.stages.discover` 记录 `snapshot_id`、`filter_rules`、`returned/candidate/selected`；
- 分析批次与重分析：
  - 每次 `collect` 记录批次；
  - 重分析必须写 `reanalyzed_from=<旧批次>`，不得原地覆盖历史分析；
- 已完成人工评选的基线运行只读保存，后续实验另建副本。

## 11. 实现拆分

### 11.1 `discover.py`

- `RankingOptions(rid, limit, filters)`。
- `ranking_page(client, rid)`：请求、校验 `data.list`、取 `note`。
- `normalize_ranking_item(item, position)`。
- `discover_ranking(client, options, log)`：按 §3.3 顺序处理，组装 §6 契约。
- 过滤规则常量 `RANKING_FILTER_RULES="ranking-v1"`。

### 11.2 `cli.py`

- `discover` 增加 `--hot`、`--partition`。
- 参数默认改为 `None` 以检测显式传入；关键词分支回填默认。
- `--hot` 分支校验 `1 ≤ limit ≤ 10`、互斥参数、rid。
- 失败写入 `discovery/stopped.json`；`fetch` 等命令增加有效性检查（缺 `videos.json` 或 stopped 即报错）。
- `phase0` 不变。

### 11.3 `evidence.py` / `analyze.py`

- `build_evidence` 支持空关键词：文稿走 hybrid；弹幕按峰值取样；不做评论/简介。
- 无文稿、有弹幕/评论证据时用 `comments`；只有标题时用 `metadata_only`，不生成文稿结论。
- Q13 逻辑不变。

### 11.4 `report_analysis.py`

- 头部按 `source` 分支；榜单模式不出现空关键词行。
- 分区分布与分母；不输出昵称。
- 暂缓标签/标题高频词。

## 12. 测试计划

### 12.1 单元

- 归一化：stat 字段、时长、分区、rank。
- 过滤/去重顺序：A、短视频 B、重复 A、播放更高的 C；`limit=2` → 入选 A 和 C，`rank` 分别为 **1、4**；`returned=4`、`candidate_count=2`、`selected_count=2`。
- 分区：rid=0 多分区；rid=4 仅游戏子分区；无效 rid `-400`。
- 空榜：`returned=0` → `value=empty`、`selected_count=0`、退出 0。
- `limit` 0/11 → 参数错误，退出 2。

### 12.2 CLI（FakeClient）

- `--hot` 默认超时/请求数正确，`query.source=ranking`。
- `--hot --partition 4` 落盘 rid。
- `--hot` + `--keyword/--days/--pages/--page-size/--exhaustive` → 退出 2。
- 平台拦截 → 退出 3、无 `videos.json`；日预算 → 退出 3；单次预算 → 退出 2。
- 缺 `videos.json` 的 stopped 运行被 `fetch` 拒绝。
- 历史运行缺 `query.source` 按关键词处理。
- 关键词发现回归不变。

### 12.3 报告

- 榜单模式头部含“排行榜快照”与 `返回/候选/入选/分析` 分母。
- 无空关键词行；无 UP 昵称；Q13 脱敏回归。
- 关键词模式头部不变。

### 12.4 Q13 与证据

- 独立进程 `python -m bili_radar analyze --emit-jobs → collect → report` 覆盖：标题/文稿/@昵称/弹幕昵称、跨视频昵称、短昵称规则、生成后修改源文稿拒绝、同批次三次收集归档。



- 空关键词 + 仅标题 → 只有标题证据、`metadata_only`；
- 空关键词 + 弹幕 → `comments`；
- 空关键词 + 文稿 → hybrid 证据，Q13 通过；
- 空关键词 + 弹幕 → 峰值样本，不重建全文。

## 13. 验收标准

- [x] M1–M4 已完成；M4 于 2026-12-06 正式签收。
- [x] 全套测试与新增回归全绿；`compileall` 通过。
- [x] 全站快照：`returned`、`candidate_count`、`selected_count` 准确，rank 保序。
- [x] 分区快照 rid 与视频 `partition` 分开保存，不推断分区名。
- [x] `limit` 超出 1–10 报错；不突破 40 条/4000 字证据预算。
- [x] 平台拦截/日预算/单次预算/网络失败/结构异常/空榜行为符合 §8。
- [x] 真实验收：A4 ≥7/10；正式统计引文 100% 可回查；通过/材料不足/拒绝/待处理与冻结榜单逐条对账；Q13 终检通过；报告、正式分析、JSONL 一致。
- [x] 全站排行榜 A8/A8-L 双指标：A8 保留全样本实际结果与 70% 目标；A8-L ≥70% 且有效样本量 ≥5；本次 A8=4/10，A8-L=4/5=80%，按批准口径签收。
- [x] 样本 <10 条或空榜时，按实际样本量展示与判定。

## 14. 风险

| 风险 | 缓解 |
|---|---|
| 榜单接口策略变化/412 | M1 已验证；失败按 §8 中止，不降级；保留 `note` 与快照 |
| 返回条数不固定 | 全部用 `returned`，不假设 100 |
| 分区名不可得 | 显示 rid；`partition_name=null` |
| 无关键词证据不足 | `metadata_only` 如实标记；不推断；A4 单独统计 |
| 报告误读为趋势 | 固定文案 + 快照时间 + 分母 |
| 历史实验被覆盖 | 快照文件、批次、`reanalyzed_from`、只读基线 |

## 15. 已确认事项

| 问题 | 决定 |
|---|---|
| `--hot` + `--keyword` | 报错，退出 2，禁止静默忽略 |
| 榜单模式 `--days` | 不保留；显式传 `--days/--pages/--page-size/--exhaustive` 都报错 |
| 分区示例 | M1 只验证 rid=0/4/999999；文档不写 188 为正式示例，默认 0 |
| 第一期 `popular` | 不支持，不自动降级 |

## 16. 里程碑

| 阶段 | 内容 | 状态 |
|---|---|---|
| M1 | 接口探针与实测报告 | 已签收 |
| 设计修订 | 本文件 + M1 报告 | 已签收 |
| M2 | discover 榜单模式 + CLI | 已签收 |
| M3 | 证据/报告兼容 + 测试 | 已签收 |
| M4 | 真实全站排行榜验收 | **2026-12-06 正式签收** |

> 2026-12-06 决定：全站排行榜场景正式采用 A8 + A8-L 双指标；A8 保留全样本分母与 70% 目标，A8-L 门槛 ≥70%、有效样本量 ≥5。本次 A8=4/10=40%，A8-L=4/5=80%；A8-L 达标，M4 签收。详见 `docs/M4-ACCEPTANCE.md` 与 `docs/A8-L-DESIGN.md`。
