# bili-radar v0 验收用例

> 与 [设计文档 v0](./DESIGN-v0.md) 配套。五个用例分别锁死：**Top N 与覆盖度**、**证据入库**、**v0 能回答的问题**、**模型输入边界**、**运行类验收（A1/A2/A6）**。
>
> 输入是确定性 fixture，期望结果逐项可断言。实现完成前这是测试规格；实现完成后按 §6 回归。

| 项 | 值 |
| --- | --- |
| 状态 | 规格 v0.2，待 CLI/L2 实现后回归 |
| 日期 | 2026-11-26 |
| 依赖 | [schema](../schemas/analysis.schema.json)、[分析向量](../schemas/vectors/)、[运行 fixture](./fixtures/runtime-fixtures.json) |
| 通过标准 | 全部断言通过，无"跳过未测" |

---

## 0. 使用说明

- fixture 均为人工构造，只验证逻辑；真实运行数据必须来自接口并带来源记录。
- `schema` 校验 = L1；证据规则 = L2；报告统计 = L3。三层必须分开执行。
- 术语见设计文档 §5.3。
- 标注 **已运行 / 待实现**：13 个分析向量的 L1 校验已运行；Phase 1 的发现/限额/运行目录离线回归 29 项已运行；L2/L3 与报告断言待实现后回归。

---

## 1. AC-1：Top N 的定义与覆盖度

### 1.1 规则

| 编号 | 规则 |
| --- | --- |
| R1.1 | 排序键：`play` 降序 → `pubdate` 降序 → `bvid` 升序；同输入同输出 |
| R1.2 | `coverage=complete` 当且仅当：到达自然末页 + 各页成功 + `platform_truncated=false` + 所有候选入榜资格已判定；此时 `stop_reason=natural_end` |
| R1.3 | `coverage=partial` 时 `stop_reason` 取：`limit_reached`、`budget_exhausted`、`page_failed`、`page_incomplete`（响应缺 `data`，或平台声明还有后续页但当前页为空/过短）、`request_cap`、`platform_truncated`（自然末页但结果集触达上限）、`blocked`（拦截重试耗尽） |
| R1.4 | `stop_reason` 必须始终存在，且与 `coverage` 配对：`complete` 只配 `natural_end` |
| R1.5 | 跨页出现"下一页任一条 `play` > 上一页最小 `play`" → `ordering_anomaly=true` 并记录页码；按**已保存播放数**整体重排 |
| R1.6 | `ordering_anomaly` 与 `coverage` 独立：可 complete+anomaly，也可 partial+无异常 |
| R1.7 | 报告标签：`partial` → "已取候选中的前 N"；`complete` → "本次查询全量候选中的前 N"；N 为实际条数 |
| R1.8 | `--exhaustive` 同样受 4.4 请求预算约束；预算耗尽即 `partial/budget_exhausted` |
| R1.9 | `skip_seen` 只复用产物，不改变入榜资格；`--only-new` 才排除已分析视频 |
| R1.10 | 过滤后不足 `limit` 时，N 取实际条数并列出过滤原因统计 |
| R1.11 | `platform_truncated` 是**独立事实字段**：`numResults` 触及平台上限（默认 1000）即为 `true`；它可与 `limit_reached`/`page_failed` 并存，不覆盖实际停止原因 |
| R1.12 | 平台声明还有后续页（`page < num_pages`）而当前页为空或过短时，不得判 `natural_end`；空页记 `page_incomplete`，短页继续翻下一页 |
| R1.13 | 成功响应缺少 `data` → `page_incomplete`，不得计入已取页数 |
| R1.14 | 平台拦截重试耗尽 → `stop_reason=blocked`，整条命令中止（退出码 3），保存部分产物，且不再发起时间窗探测 |
| R1.15 | 运行目录唯一：同秒、同参数启动两次必须得到两个目录；产物用临时文件 + 原子替换，读取互不覆盖 |

### 1.2 Fixture A（13 条候选，3 页）

```json
{
  "query": {"keyword": "AI工具", "days": 30, "order": "click", "page_size": 5, "limit": 5},
  "num_results": 13,
  "num_pages": 3,
  "pages": [
    {"page": 1, "code": 0, "items": [
      {"bvid": "BV1000000001", "play": 100, "pubdate": "2026-11-20"},
      {"bvid": "BV1000000002", "play": 90,  "pubdate": "2026-11-19"},
      {"bvid": "BV1000000003", "play": 80,  "pubdate": "2026-11-18"},
      {"bvid": "BV1000000004", "play": 70,  "pubdate": "2026-11-17"},
      {"bvid": "BV1000000005", "play": 60,  "pubdate": "2026-11-16"}
    ]},
    {"page": 2, "code": 0, "items": [
      {"bvid": "BV1000000006", "play": 50, "pubdate": "2026-11-15"},
      {"bvid": "BV1000000007", "play": 40, "pubdate": "2026-11-14"},
      {"bvid": "BV1000000008", "play": 35, "pubdate": "2026-11-13"},
      {"bvid": "BV1000000009", "play": 30, "pubdate": "2026-11-12"},
      {"bvid": "BV1000000010", "play": 20, "pubdate": "2026-11-11"}
    ]},
    {"page": 3, "code": 0, "items": [
      {"bvid": "BV1000000011", "play": 10, "pubdate": "2026-11-10"},
      {"bvid": "BV1000000012", "play": 5,  "pubdate": "2026-11-09"},
      {"bvid": "BV1000000013", "play": 1,  "pubdate": "2026-11-08"}
    ]}
  ]
}
```

**Fixture B（逆序）**：在 A 的第 2 页把第 2 条替换为 `{"bvid":"BV1000000014","play":75,"pubdate":"2026-11-15"}`。

**Fixture C（过滤）**：13 条，时长如下；边界值 `7200` 必须保留。

| # | 时长(s) | 结果 |
| --- | --- | --- |
| 1 | 356 | 保留 |
| 2 | 224 | 保留 |
| 3 | 7200 | 保留（上界含） |
| 4 | 20 | 丢弃 `duration_min` |
| 5 | 15 | 丢弃 `duration_min` |
| 6 | 10 | 丢弃 `duration_min` |
| 7 | 25 | 丢弃 `duration_min` |
| 8 | 8000 | 丢弃 `duration_max` |
| 9 | 7500 | 丢弃 `duration_max` |
| 10 | 7300 | 丢弃 `duration_max` |
| 11 | 9000 | 丢弃 `duration_max` |
| 12 | 12000 | 丢弃 `duration_max` |
| 13 | 7201 | 丢弃 `duration_max` |

期望：`rejected.duration_min=4`、`rejected.duration_max=6`、N=3。

**Fixture D（平台截断）**：`num_results=1000`、`num_pages=50`。默认 `limit=5` 时第 1 页凑满即停 → `partial/limit_reached` 且 `platform_truncated=true`；`--exhaustive` 翻到末页 → `partial/platform_truncated` 且 `platform_truncated=true`。

### 1.3 用例与期望

| 用例 | 输入/动作 | 期望 |
| --- | --- | --- |
| AC-1.1 完整取完 | Fixture A + `--exhaustive` | `coverage=complete`；`stop_reason=natural_end`；`ordering_anomaly=false`；前五 `100,90,80,70,60`；标签"本次查询全量候选中的前 5"；`pages_fetched=3` |
| AC-1.2 正常提前停止 | Fixture A，默认模式，`limit=5` | `coverage=partial`；`stop_reason=limit_reached`；N=5；标签"已取候选中的前 5"；`pages_fetched=1` |
| AC-1.3 预算耗尽 | Fixture A + `--exhaustive`，取完第 1 页后预算耗尽 | `partial/budget_exhausted`；N=5；报告出现预算说明 |
| AC-1.4 跨页逆序 | Fixture B + `--exhaustive` | `complete/natural_end`；`ordering_anomaly=true` 且记录 page=2；重排后前五 `100,90,80,75,70`；报告注明已重排 |
| AC-1.5 取页失败 | Fixture A + `--exhaustive`，第 2 页 `-412` 退避后仍失败 | `partial/page_failed`；仅第 1 页候选；N=5 |
| AC-1.6 平台截断 | Fixture D，默认模式 | `partial`；`stop_reason=limit_reached`；`platform_truncated=true`；不得标 complete |
| AC-1.7 复用不改榜 | Fixture A 连跑两次（第二次 `skip_seen=true`） | 两次 ranking 成员/顺序一致；第二次标"复用已有产物" |
| AC-1.8 只看新视频 | AC-1.7 + `--only-new` | 返回 `50,40,35,30,20`；第一次榜单不受影响 |
| AC-1.9 样本不足 | Fixture C + `--exhaustive` | `complete/natural_end`；N=3；`rejected.duration_min=4`、`duration_max=6`；标签"前 3" |
| AC-1.10 同分排序 | 两条同 `play`、`pubdate` 不同 | 较新在前；同 `pubdate` 则 `bvid` 升序 |
| AC-1.11 冻结榜单 | 同一秒、相同参数启动两次 | 两个独立运行目录；两份 `videos.json` 均可独立读取且内容不同；无 `.tmp` 残留 |
| AC-1.12 空页但声明还有页 | 第 1 页 5 条、第 2 页 0 条、`num_pages=3` | `partial/page_incomplete`；不得 `natural_end` |
| AC-1.13 响应缺 data | 成功响应 `{"code":0}` 无 `data` | `partial/page_incomplete`；`pages_fetched` 不增加 |
| AC-1.14 截断后取页失败 | 第 1 页 `numResults=1000`，第 2 页失败 | `partial/page_failed` 且 `platform_truncated=true`（两个事实都在） |
| AC-1.15 拦截中止 | 持续 429，重试耗尽 | `stop_reason=blocked`；命令退出码 3；不发起窗口探测；保存 `videos.json`/`phase0.json` |

### 1.4 断言清单

1. `stop_reason` 与 `coverage` 必须成对出现，且 `complete` 只允许 `natural_end`；
2. `partial` 时报告文案必须含"已取候选中的前"；
3. `complete` 时报告文案必须含"本次查询全量候选中的前"；
4. `--exhaustive` 遇预算耗尽仍必须是 `partial`；
5. `skip_seen` 不得改变 ranking 成员与顺序；
6. 实际条数 N 与 `videos.json` 长度一致；
7. `ordering_anomaly` 与 `coverage` 各自独立，缺一即失败；
8. `platform_truncated` 是独立布尔字段，可与 `page_failed`/`limit_reached` 并存；
9. 平台声明还有页时，空页或缺 `data` 必须是 `page_incomplete`，不得 `natural_end`；
10. `blocked` 时退出码非 0，且不得继续时间窗探测；
11. 同秒同参运行目录不同，且无 `.tmp` 残留。

---

## 2. AC-2：证据入库

### 2.1 三层

```text
L1 结构校验（schema） → 失败：整份拒绝，进 rejected/，不进入 L2
L2 证据校验（规则）   → 失败：拒收该条结论；整份无有效结论 → insufficient_material
L3 统计（report）     → 只汇总 verified；failed/unverifiable 不计
```

### 2.2 规则

| 编号 | 规则 |
| --- | --- |
| R2.1 | `quote` 必须命中 `evidence_id` 对应素材：`exact` 或 `normalized`（空白/全半角/标点/大小写） |
| R2.2 | `normalized` 命中后，用素材原文回填 `quote`，并由 L2 在结论上写入 `match="normalized"`；`exact` 写 `match="exact"`。`match` 是 L2 写入的字段，模型输出不需要提供 |
| R2.3 | 未命中 → `verification=failed`，拒收，不得进入统计 |
| R2.4 | `claim_type` 与 `evidence_source` 合法组合：`title_claim`→title/cover/description；`audience_reaction`→comment/danmaku；`transcript_observation`→transcript |
| R2.5 | `transcript_observation` 必须带 `time_anchor`，且：`page` 存在于分 P 列表、`0 ≤ start_s ≤ end_s ≤ 该 P 时长`、引文必须出现在该时间区间内的字幕段 |
| R2.6 | 弹幕类结论的 `time_anchor` 必须与该弹幕自身时间一致（±1s），且只支持"该时刻出现该反应"；`title_claim`/`audience_reaction`（评论）不得带时间锚点 |
| R2.7 | **有无文稿以本地素材为准**：L2 读取 `transcripts/<bvid>.json` 的实际 `source` 与可用 `segments`；本地 `source=none` 或无可用段时，`evidence_level` 不得为 `transcript`，且 `hook=null`、`structure=[]`、`scores.hook=null`、`scores.structure=null`；违反者整份拒绝，分数不进入报告 |
| R2.8 | `correction` 只能另存并标依据，不参与匹配、不替换 `quote`；归一化命中 ≠ ASR 错字 |
| R2.9 | `verified` = 命中 + 组合合法 + 锚点合规 + 未越出 §5.5 证据范围 |
| R2.10 | 只有标题类已验证结论的视频**仍保存分析文件**并计入标题公式统计，但**不计入 A4**；A4 要求 ≥7/10 条视频各有 ≥1 条 verified 且 `claim_type≠title_claim` 的结论 |
| R2.11 | 整份无任何 verified 结论 → `insufficient_material`，不产出分析文件，报告单列 |
| R2.12 | 所有进入统计的引文必须 100% 可回查 |
| R2.13 | **脱敏回查**：模型引文必须先与本地 `sent_text` 命中，再按 `redactions` 逆映射回原文并核对 `original_span`；本地保存 `evidence_id → sent_text / original_text / original_span / redactions`，原始昵称与映射不发送、不写报告 |

### 2.3 证据 fixture

| ID | 来源 | 内容/位置 |
| --- | --- | --- |
| E0 | 标题 | `视频样本 D3A64` |
| E1 | 评论（rpid 本地映射） | `找不到信息就喜欢瞎编` |
| E2 | 字幕 P1 [0.0, 12.0] | `今天聊聊一个大家都很关心的问题` |
| E3 | 弹幕 P1 8.0s | `这也太真实了` |
| E4 | 字幕 P2 [0.0, 10.0] | `第二集开场白` |
| E5 | 简介（已脱敏） | `sent_text`：`合作请联系 @用户1 获取 AI工具模板…`；`original_text`：`合作请联系 @老王说AI 获取 AI工具模板…`；`redactions`：`@老王说AI → @用户1`；`original_span=[0,22]` |

### 2.4 测试向量

向量位于 [`schemas/vectors/`](../schemas/vectors/)。

| 向量 | L1 结构 | L2 证据 | L3 统计 | 说明 |
| --- | --- | --- | --- | --- |
| `valid-comments-only.json` | 通过 | 通过（`match=exact`） | 计入 | 空结构、`hook=null`、hook/structure 分为 `null` 合法 |
| `invalid-missing-evidence-source.json` | **失败** | — | — | 缺 `evidence_source` |
| `invalid-score-out-of-range.json` | **失败** | — | — | `scores.evidence=11` |
| `evidence-mismatch.json` | 通过 | **失败** | 不计入 | 引文不在素材里 |
| `no-time-anchor.json` | 通过 | **失败** | 不计入 | 文稿结论缺 `time_anchor` |
| `normalized-match.json` | 通过 | 通过（`match=normalized`） | 计入 | 全角空格/叹号；回填后 `quote` 等于原文 |
| `scope-violation.json` | 通过 | **失败** | 不计入 | 文稿结论用评论当来源 |
| `invalid-no-transcript-structure.json` | 通过 | **失败（整份）** | 不计入 | 纯评论样本却给了结构和结构分 |
| `wrong-time-range.json` | 通过 | **失败** | 不计入 | 引文正确、时间区间错误 |
| `danmaku-8s.json` | 通过 | 通过 | 计入 | 第 8 秒弹幕反应；只支持观众反应 |
| `title-only.json` | 通过 | 通过 | 标题统计 +1，A4 不变 | 仅标题证据仍保存产物 |
| `invalid-claims-transcript.json` | 通过 | **失败（整份）** | 不计入 | 本地 `source=none`，模型自报 `transcript` 并给出结构 |
| `redacted-mention.json` | 通过 | 通过（脱敏回查） | 计入 | 引文含 `@用户1`；逆映射后入库原文 `@老王说AI` |

### 2.5 用例与期望

| 用例 | 输入 | 期望 |
| --- | --- | --- |
| AC-2.1 exact 命中 | `valid-comments-only.json` + E1 | L2 通过；回写 `match=exact`；`quote` 不变；计入统计 |
| AC-2.2 归一化回填 | `normalized-match.json` + E1 | L2 通过；`match=normalized`；`quote` 回填为 `找不到信息就喜欢瞎编` |
| AC-2.3 引文失配 | `evidence-mismatch.json` | L1 通过、L2 失败；不进统计；原样存 `rejected/` |
| AC-2.4 缺证据源 | `invalid-missing-evidence-source.json` | L1 失败；不进入 L2 |
| AC-2.5 无文稿给结构 | `invalid-no-transcript-structure.json` | L1 通过、L2 整份拒绝；`scores.structure=5` 不得进入均值 |
| AC-2.6 时间区间错误 | `wrong-time-range.json` | L1 通过、L2 失败（E2 实际在 [0,12]） |
| AC-2.7 弹幕时间正例 | `danmaku-8s.json` | L2 通过；只能表述为"第 8 秒出现该反应"；若写成"第 8 秒发生反转"则越界失败 |
| AC-2.8 仅标题样本 | `title-only.json` | 文件生成；标题公式统计 +1；A4 计数不变；不参与非标题门槛 |
| AC-2.9 素材不足 | 无任何 verified 结论的视频 | 标 `insufficient_material`；不产出分析文件 |
| AC-2.10 脱敏回查 | `redacted-mention.json` + E5 | ① 校验前的模型输出只含 `@用户1`，不含原始昵称；② L2 按 `redactions` 逆映射，本地入库 `quote` 含 `@老王说AI`；③ 最终报告与任务书均不含原始昵称 |
| AC-2.11 自报文稿 | `invalid-claims-transcript.json`，本地 `transcripts/<bvid>.json` 的 `source=none` | L1 通过、L2 整份拒绝；`scores.structure=5` 不进入均值 |

### 2.6 断言清单

1. L1 失败不得进入 L2，也不得写 `analysis/`；
2. L2 失败结论必须带 `verification=failed` 且不出现在任何计数/均值；
3. 回填后的 `quote` 与素材子串逐字相等；
4. `match` 字段只能由 L2 写入，取值 `exact|normalized`；
5. 无文稿样本出现结构/结构分必须整份拒绝；
6. 文稿结论的时间区间与素材段不符必须拒绝；
7. 仅标题样本必须同时满足"文件生成 + 标题统计 +1 + A4 不变"；
8. 13 个向量的 L1 结果不得与 §2.4 表不符（本轮已运行）；
9. 脱敏证据必须保存 `sent_text` / `original_text` / `original_span` / `redactions` 映射；**校验前的模型输出只含匿名名**，原始昵称只出现在 L2 回填后的本地 `quote`，报告与任务书均不得出现；
10. 本地 `source=none` 时，任何自称 `transcript` 的输入必须整份拒绝；
11. 分析向量与任务书中不得出现原始昵称（原始昵称只允许存在于本地 fixture 的 `original_text` 与 `redactions`）。

---

## 3. AC-3：v0 能回答的问题

### 3.1 允许与禁止

| 问题 | v0 | 依据 |
| --- | --- | --- |
| 本次样本里哪些题材/分区常见 | ✅ | 元数据统计 |
| 哪些标题公式常见 | ✅ | `title_claim`（只说"标题包含该结构"） |
| 热评在讨论什么 | ✅ | `audience_reaction`（"有观众这样说"，不给比例） |
| 哪些视频互动率高 | ✅ | 统计值 |
| 弹幕在哪些时间点集中 | ✅ | 弹幕时间分布 |
| "第 8 秒出现了这条反应" | ✅ | 弹幕自身时间（`audience_reaction`） |
| 某题材是不是在涨 | ❌ | 需历史基线 |
| 前 3 秒如何留人 | ❌ | 需文稿 |
| 多数观众怎么看 | ❌ | 单条评论不能推断整体 |
| 第 8 秒发生剧情反转 | ❌ | 弹幕只能证明反应出现，内容结论需文稿证据 |
| 为什么会被传播 | ❌ | 只能写 `virality` 假设 |

### 3.2 报告断言

| 编号 | 断言 |
| --- | --- |
| R3.1 | 覆盖度与 `stop_reason` 标签与 `videos.json` 一致 |
| R3.2 | 报告含有效样本 n、结论类型分布、`failed`/`unverifiable`/`insufficient_material` 计数 |
| R3.3 | 进入统计的结论均带 `claim_type` 与 `verification=verified` |
| R3.4 | `virality` 段标"推测/假设"，不计入统计 |
| R3.5 | 分数均值只对非 `null` 计算并显示 n；禁止用 0 补齐 |
| R3.6 | 分析叙述（不含引文）不得出现"前 3 秒""留人""上涨/增长""多数观众"等无依据表述 |
| R3.7 | 标题类统计与非标题类统计分开呈现 |
| R3.8 | 报告末尾有"方法与局限"：v0 无文稿、无历史基线、样本非全站 |

### 3.3 Fixture E（10 条样本）

依据 [`runtime-fixtures.json`](./fixtures/runtime-fixtures.json) 的 `fixture_e`：

- 7 条**同时**有 `audience_reaction` 与 verified 的 `title_claim`；
- 1 条只有 verified 标题结论（`title-only`）；
- 2 条素材不足（`insufficient_material`）；
- 覆盖度 `partial/limit_reached`。

**期望**：分析文件 8 份（7 + 1）；A4 通过（7/10）；标题公式统计 **n=8**（7 条非标题样本各含 1 条 verified 标题结论 + 1 条仅标题样本）；`insufficient_material=2`；报告标签"已取候选中的前 N"；无 R3.6 禁用表述。

---

## 4. AC-4：模型输入边界（Q13 验收）

### 4.1 可发送规则

| 编号 | 规则 |
| --- | --- |
| R4.1 | 只发送**句子级片段**：按 `。！？；\n` 切句，每句 ≤120 字；不得发送整条评论 |
| R4.2 | 选句规则：**只发送含查询关键词的句子**；命中不足时按实际数量发送，不补齐（"单视频 ≤8 句"是上限，不是目标） |
| R4.3 | 标题可整条发送（≤200 字）；简介按句子发送，每句 ≤120 字，不得整段发送 |
| R4.4 | 每次运行 ≤40 句、总字符 ≤4000 |
| R4.5 | 用户标识（`uname`、`mid`、`rpid`）不发送；正文里的 `@用户名` 替换为 `@用户N`；URL 替换为 `[链接]` |
| R4.6 | 完整评论、完整文稿、完整简介、证据映射表不出机；任务书必须列明可发送字段清单 |
| R4.7 | 实际 prompt 必须由清单字段生成，不得夹带清单外内容 |
| R4.8 | **防还原（区间并集）**：生成 `.final.md` 后，对同一条原始评论汇总任务书与追加证据的所有片段及其原文区间；区间并集若覆盖评论全部有效字符，即为可还原。处置：把该评论所有片段替换为**一个** ≤40 字核心窗口（首个关键词命中处）；若窗口仍覆盖全文（评论 ≤40 字），跳过并记 `skipped_reconstructable` |
| R4.9 | **最终业务输入**：`analysis/jobs/<bvid>.final.md` 是唯一发给模型的内容（任务书 + 生成后追加的证据片段）；断言直接读该文件，不读模板 |
| R4.10 | 单句短评论若核心窗口等于全文（如"这个AI工具很好用"），必须跳过，不得整条发送 |

### 4.2 Fixture

使用 [`docs/fixtures/runtime-fixtures.json`](./fixtures/runtime-fixtures.json)：

`model_input` 段：

- 评论 3 句、总长 90 字（**短于 200 字**），其中第 2 句含关键词"AI工具"与引文；
- 简介 5 句、总长 220 字（>200 字），其中第 4 句含 `@老王说AI`；
- 评论作者 `小明`、`rpid=123456`。

`model_input_extra` 段：

- `single_sentence_comment`：`这个AI工具很好用`（单句、9 字、命中）；
- `multi_sentence_comment`：3 句全部命中"AI工具"，总长 142 字（每句 44–50 字，裁剪后仍短于原句）；
- `overlap_comment`：2 句、91 字，模拟 4 个 29–30 字重叠片段的原文区间 `[[0,30],[21,50],[50,79],[61,91]]`，区间并集覆盖全文；
- `redaction_evidence`：E5 的 `sent_text` / `original_text` / `redactions` / `original_span`。

### 4.3 用例与期望

| 用例 | 期望 |
| --- | --- |
| AC-4.1 短评论不整条发送 | prompt 中该评论只出现第 2 句（含引文）；第 1、3 句不得出现；发送片段 ≤120 字 |
| AC-4.2 长简介不整段发送 | prompt 中简介只出现命中句；整个简介（220 字）不得出现；任何连续 121 字不得出现 |
| AC-4.3 `@` 脱敏 | prompt 含 `@用户1`；不得含 `老王说AI`、`小明`、`123456` |
| AC-4.4 清单与上限 | 任务书列明字段清单；单视频 ≤8 句、单次 ≤40 句、总量 ≤4000 字 |
| AC-4.5 完整素材不出机 | prompt 不含完整评论/完整文稿；证据映射表内容不出现 |
| AC-4.6 单句可还原 | `single_sentence_comment` 必须跳过；`final.md` 不含该句；记 `skipped_reconstructable=1` |
| AC-4.7 多句全命中 | 按区间并集判定后，该评论收敛为**一个** ≤40 字窗口（只剩 1 段）；`final.md` 不含完整评论与任何完整句子 |
| AC-4.8 最终输入复检 | 直接读 `final.md`；生成后追加的证据片段也在检查范围内；上面所有反例仍成立 |
| AC-4.9 重叠片段 | `overlap_comment`：4 段区间并集覆盖全文，必须触发防还原；最终该评论只剩 1 段 ≤40 字，区间并集 < 全文；不得出现可拼接出全文的组合 |

### 4.4 断言

1. 直接读取生成的 `analysis/jobs/<bvid>.final.md`，按上表做字符串断言；
2. 对评论/简介做"任意连续 121 字不得出现"的滑窗检查；
3. 用户标识与原始 `@` 昵称出现即失败；
4. 任务书字段清单缺失即失败；
5. 可还原检查按**区间并集**：对同一条评论，所有发送片段的区间并集覆盖的有效字符数必须 < 全文有效字符数；覆盖时必须只剩 1 个 ≤40 字窗口或整条跳过；不得用字符串拼接比对代替；
6. 重叠片段反例（`overlap_comment`）必须触发收敛：最终只剩 1 段、区间并集 < 全文；
7. 断言对象必须是 `.final.md`（含追加内容），不得只查任务书模板；
8. `skipped_reconstructable` 的计数必须出现在任务书与报告的数据质量段。

---

## 5. AC-5：运行类验收（A1/A2/A6）

### 5.1 A1 元数据完整性

- 完整性定义：单条记录 `play/like/coin/favorite/share/reply/danmaku/duration_s/pubdate` 九项全部非空，且 `duration_s > 0`。
- 本地缺失必须如实保留，不得用默认值补齐；缺 `duration_s` 的分析对象在写入前被拒收。
- 模型输出里的统计值不参与判定，九项一律由冻结榜单 + 本地详情回填覆盖。
- 输入：fixture 的 `a1_pass`（10 条，1 条缺 `like`）→ 9 条完整 → **通过**；`a1_fail`（2 条缺字段）→ 8 条完整 → **失败**。

### 5.2 A2 增强信号与失败区分

- 输入：fixture 的 `a2`。
- 口径：热评 ≥20 条或弹幕 ≥50 条视为可用；
- 来源状态必须区分 `ok` / `empty` / `failed` / `skipped`：合法空结果记 `empty`，缺 `data` 或非 XML 响应记 `failed`；
- 单来源失败不得阻断另一来源，也不得中止后续视频；平台拦截仍整条命令停止；
- `BV1000000209`（3 条评论）→ `collected_but_low`，**不得计入失败**；
- `BV1000000210`（HTTP 412）→ `fetch_failed`，单列；
- 期望：可用 8 条 → A2 通过；失败 1 条、低信号 1 条分别列出。

### 5.3 A6 运行验收

记录并断言：

| 字段 | 期望 |
| --- | --- |
| `started_at` / `ended_at` | 覆盖 discover 到 report |
| `wall_clock_s` | 总耗时（含 Agent 等待），只记录、不设阈值 |
| `agent_wait_s` | Agent 推理等待，单独记录 |
| `wall_clock_excluding_agent_wait_s` | **≤300 秒**，以这一项验收 |
| `cli_model_api_calls` | 0（**CLI 发起的外部模型 API 调用次数**） |
| `external_api_cost_cny` | 0 |

### 5.4 断言

1. A1 的"记录级完整"必须按九项全非空判定，不得用字段非空率；`duration_s` 缺失或为 0 不得算完整；
2. A2 必须区分低信号与采集失败，并记录每个来源的 `ok/empty/failed/skipped`；
3. A6 必须用实际计时与调用记录核对：验收只看扣除等待后的耗时，零调用指 CLI 发起的外部模型 API 调用次数；
4. 最终分析对象在写入 `analysis/` 前必须再用 schema 校验；失败写 `rejected/`，不得只报"通过"；
5. A4 分母固定为冻结榜单的 N 条视频，不得用"已分析数"作分母；
6. 任务书以最终保留的整组文件核验：证据 ≤40 条、文本 ≤4,000 字；标题、标签、分区、简介中的 `@昵称` 与 URL 一律脱敏；
7. `collect` 必须校验文件名 = 内容 BV = 证据 BV；重收失败要删除旧分析并留下可回查的拒绝记录；
8. 限额的读取、检查、扣减、写回必须在同一跨进程锁内完成，日期以操作当时为准。

---

## 6. 实现后的回归方式

1. L1：用 [schema](../schemas/analysis.schema.json) 校验 13 个向量，与 §2.4 比对（本轮已运行 L1）；
2. L2：按 §2.3 证据 fixture 驱动，断言命中方式、回填、锚点、本地 `transcripts` 判定、脱敏逆映射、无文稿约束、标题样本统计；
3. AC-1：用 Fixture A–D 驱动 discover 的排序/覆盖度/`stop_reason`/标签；
4. AC-3：用 Fixture E 渲染报告，按 R3.1–R3.8 做文本与统计断言；
5. AC-4：读取 `analysis/jobs/<bvid>.final.md`，按 §4.3 做字符串、滑窗与"防还原"断言；
6. AC-5：用 runtime fixtures 与运行日志核对 A1/A2/A6；
7. 离线回归（Phase 1 已运行）：29 项 pytest，覆盖发现资格/覆盖度、限速/拦截/日预算、运行目录冻结与原子写、命令中止；
8. 全部用例必须进 CI，失败即阻断。

---

## 7. 与设计文档的对应关系

| 设计文档 | 验收用例 |
| --- | --- |
| §1.3 A1、A2、A6 | AC-5 |
| §4.5 数据边界 | AC-4 |
| §4.8 覆盖度与排序质量 | AC-1 |
| §5.4 校验分层（含本地素材判定与脱敏回查） | AC-2 |
| §5.5 `verified` 语义 | AC-2、AC-3 |
| §5.6 报告结构 | AC-3 |
| Q13 = A | AC-4 |
