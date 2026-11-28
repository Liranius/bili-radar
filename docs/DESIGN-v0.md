# bili-radar 设计文档 v0

| 项 | 值 |
| --- | --- |
| 状态 | 评审修订稿（v0.1），待复审 |
| 日期 | 2026-11-24 初稿；2026-11-25 澄清；2026-11-26 评审修订 |
| 配套文档 | [验收用例 ACCEPTANCE-v0.md](./ACCEPTANCE-v0.md)、[分析 schema](../schemas/analysis.schema.json)、[测试向量](../schemas/vectors/) |
| 来源 | 早期方案讨论（本机归档）（2026-10-19 → 2026-11-24）、2026-11-25 会话澄清、两轮评审意见 |
| 目标读者 | 项目发起人、实现者、验收者 |
| 一句话 | 把「关键词 → 高播放视频 → 素材（v0.1 起含文稿）→ 可回查的结构化结论 → 跨视频报告」做成一条可复跑、可验收的本地流水线 |

---

## 0. TL;DR

- **薄流水线，不做平台**：`discover → fetch → analyze → report` 四个确定性命令，外加 `SKILL.md` 说明何时用、怎么验收。
- **v0 没有文稿**：不登录、不做 ASR，所以只有包装层（标题/封面/分区/统计）与观众层（评论/弹幕）。文稿与口播级爆点放到 v0.1（本地 ASR）。
- **三件事分得很开**：排名与覆盖度分开记录；结构校验与证据校验分开执行；结论类型、证据来源、验证状态分开标注。
- **证据可回查是硬约束**：进入统计的每条引文都必须命中素材原文；热评只能证明"这位观众这样说"，不能证明视频内容或传播原因。
- **v0 的回答边界写在验收里**：只回答"本次样本里哪些题材/标题公式常见、热评在讨论什么、弹幕在哪些时间点集中"，不回答"在涨""前 3 秒如何留人""为什么传播"。
- 技术主干：Python 3.9+、CLI + SKILL.md、运行目录文件存储、单关键词 Top 10、按需手动、分析由 Agent 执行（成本 0）。

---

## 1. 背景与目标

### 1.1 需求拆解

| # | 环节 | 输入 | 输出 | 主要难点 |
| --- | --- | --- | --- | --- |
| 1 | 发现 | 关键词 + 时间窗 + 其他特征 | 按播放排序的候选清单 | 时间窗语义、搜索噪声、限速、**榜单完整性** |
| 2 | 转写 | 视频 / 分 P | 带时间锚点的文稿 | 登录态、字幕覆盖、ASR 成本（v0 不做） |
| 3 | 增强 | 视频、评论、弹幕、封面 | 观众反应与传播信号 | 接口稳定性、**证据范围** |
| 4 | 分析 | 增强信号（v0）／+ 文稿（v0.1） | 结构化结论 JSON | 证据约束、schema 合规 |
| 5 | 聚合 | N 份单条分析 | 跨视频报告 / 可复用数据 | 不把推测写成因果 |

> 术语：需求里的"TTS"应为 **ASR**（语音转文字）。OCR 不是字幕主路径，v0 不做。

### 1.2 v0 目标

给定 `关键词 + 时间窗 + Top N`，一次运行产出：

1. 候选清单（含播放/点赞/时长/发布时间）+ **排名与覆盖度分列记录**；
2. 每条视频的素材记录（v0 为 `source=none` + 原因；v0.1 替换为带 `[mm:ss]` 的文稿）；
3. 每条视频一份通过**结构校验与证据校验**的分析 JSON：有任一 `verified` 结论就产出（**仅标题结论也产出**，但不计入 A4）；完全无有效结论的视频标 `insufficient_material`，不产出；
4. 跨视频 Markdown 报告 + `analysis.jsonl` + `summary.csv`，报告显式标注覆盖度、有效样本数与结论类型分布。

### 1.3 验收标准（已定 Q15，无文稿版）

| # | 标准 | 判定方式 |
| --- | --- | --- |
| A1 | 10 条视频，≥9 条**记录级**元数据完整 | 每条记录必须含 `play/like/coin/favorite/share/reply/danmaku/duration_s/pubdate` 九项非空；不足 9 条即失败（不再用"字段非空率"混算）；样本见 [AC-5.1](./ACCEPTANCE-v0.md) |
| A2 | 非空样本中，至少 80% 的视频具有可用增强信号时 A2 达标；空榜单无法判定 | 热评 ≥20 条或弹幕 ≥50 条；采集失败单列 `fetch_failed`，不得与"视频本身评论少"混为一谈；对照见 [AC-5.2](./ACCEPTANCE-v0.md) |
| A3 | 所有产出的分析 100% 通过结构校验 | schema 校验 + 测试向量回归 |
| A4 | ≥7/10 条视频产出**有证据**的分析 | 每条至少有 1 条 `verification=verified` 且 `claim_type≠title_claim` 的结论；**所有进入统计的引文 100% 可回查** |
| A5 | 没有无依据结论进入统计 | 证据校验失败即拒收；`failed`/`unverifiable` 一律不计入 |
| A6 | 扣除 Agent 等待后的耗时 ≤300 秒，CLI 发起的外部模型 API 调用次数为 0 | 分别记录总耗时、Agent 等待耗时、扣除等待后的耗时；成本 0 元；见 [AC-5.3](./ACCEPTANCE-v0.md) |
| A7 | 报告只回答 v0 能回答的问题 | 按 [AC-3](./ACCEPTANCE-v0.md) 的允许/禁止清单文本检查 |

详细断言见 [ACCEPTANCE-v0.md](./ACCEPTANCE-v0.md)。v0.1 恢复"≥7 条有文稿"与文稿级抽检。

### 1.4 非目标（v0 明确不做）

- 全站爬取、实时监控、历史趋势库（"在涨"需要双时间快照，v0 没有）；
- 自动发布、MP4 合成、配音、封面生成；
- 多用户、账号体系、Web 服务、对外 API；
- 文稿级爆点、口播结构、前 3 秒钩子（都依赖文稿）；
- 商业数据平台替代（飞瓜等付费源不在范围）。

---

## 2. 事实基础

设计结论要能分清"归档证明的""本轮实测的""上游说的""还没验证的"。下表每条都带证据来源等级。

### 2.1 接口能力矩阵

| 能力 | 接口 | 证据来源等级 | 说明 |
| --- | --- | --- | --- |
| 关键词搜索 + `order=click` 按播放降序 | `/x/web-interface/search/type` | 归档已验证 | 归档中同关键词返回结果确实按 `play` 降序 |
| 时间窗参数生效 | 同上的 `pubtime_begin_s/end_s` | 单次对照观测 | 无窗首条约 1,679 万播放（2023-11），加窗首条约 68.9 万（2026-10-31）；两次 `page_size` 为 20/5，无法单独归因，需同参数双窗复验 |
| 匿名 Cookie 必要 | 首页 `buvid3` | 本轮实测（未归档） | 无 Cookie 直接请求返回 412；取到 `buvid3` 后同请求 200 |
| 视频详情 `stat` / `pages` | `/x/web-interface/view` | 归档已验证 | 含 `like/coin/favorite/share`；`tname` 可能为空串 |
| 详情顶层 `tags` | 同上 | **归档证伪** | 归档响应无顶层 `tags`；标签来自搜索结果的 `tag` 字段（逗号分隔），分区用搜索的 `typename` |
| 字幕轨状态 | `/x/player/wbi/v2`、`/x/player/v2` | 归档已验证 | 匿名返回 `need_login_subtitle=true`、`subtitles=[]` |
| 已取得的字幕 URL 能否匿名下载 | `aisubtitle.hdslb.com` | 待验证 | 归档从未取到过字幕 URL，不能把"需登录"当已证事实 |
| 热门评论 | `/x/v2/reply/main` | 本轮实测（未归档） | 匿名可读，按热度，带点赞数 |
| 弹幕 | `/x/v1/dm/list.so` | 本轮实测（未归档） | 返回 raw deflate 压缩 XML；弹幕自带时间位置 |
| 二维码登录 | `passport.../qrcode/{generate,poll}` | 本轮实测（未归档） | 接口可用，未实际扫码 |
| 综合热榜 | `/x/web-interface/popular` | 归档已验证 | 返回 `code=-352` |

> 标注规则：`归档已验证` = 归档里有原始响应可核对；`本轮实测（未归档）` = 本次会话探测过但未写入归档；`上游说明` = 仅第三方文档声称；`待验证` = 没有证据。

### 2.2 四个硬约束

1. **限速极敏感**：同分钟第二次请求就可能吃 `-412`，`-352` 更重，且会连累后续接口。
2. **本次匿名样本未取得站内字幕**：两次播放器响应都返回空字幕数组（`need_login_subtitle=true`），因此 **v0 按无文稿处理**。这不等于"匿名访问一律取不到字幕"，也不决定站点规则；**本地 ASR 是独立的转写路径**（v0.1），不依赖站内字幕。
3. **搜索结果有噪声**：蹭 tag、广告、超长合集都会出现。
4. **关键词是搜索词，不是标题过滤器**：播放第一的视频标题里往往没有关键词本体，字面过滤会筛掉真第一名。

### 2.3 设计推论

| 推论 | 影响 |
| --- | --- |
| 不能让模型循环请求 | 必须有 CLI 做限速、退避、缓存、批量状态 |
| 字幕链路必须有"无字幕"分支且诚实标注 | 分析契约要能表达"未观察"，不能用占位分数 |
| 发现层必须记录"为什么留下/丢弃"与"榜单是否完整" | 排名与覆盖度是两个独立输出 |
| 证据必须能回查到具体素材条目 | 需要本地证据 ID 与来源映射 |

### 2.4 合规事实

分三段，避免把判断写成事实。

**（1）协议原文**：B站《用户使用协议》5.6(3) 禁止未经书面许可"以任何方式（包括但不限于机器人软件、蜘蛛软件、爬虫软件等任何自动程序、脚本、软件）……获取平台的服务、内容、数据"。**按协议定性，本项目属于未授权自动化访问，限速再克制也不改变这一点。**

**（2）社区观测**：公开实践（[bili-agent](https://pypi.org/project/bili-agent/1.2.0/)、[asr-polish](https://pypi.org/project/asr-polish/0.15.0/)）显示风控按 IP + 账号记，只读低频最常触发的是临时拦截；新注册账号风控更严是第三方经验。这些都**不是平台规则，也不构成处罚上限的保证**。

**（3）项目选择**：只读、低频、不规避、不公开分发完整素材（分析所需的短引文按 §4.5 的边界发送）、登录可选。v0 不登录，因此零账号风险；IP 层风险仍在，由请求预算控制。

---

## 3. 技术选型

### 3.1 现成方案对比

| 方案 | 覆盖 | 可用性 | 判定 |
| --- | --- | --- | --- |
| [`dsh-bili-watch`](https://github.com/Sacredbluedragon/dsh-bili-watch) | 搜索、字幕、ASR、OCR、评论、弹幕、封面、抽帧 | Windows，CLI + DSH 插件，MIT | 数据层候选；无内置限速，非分析器 |
| [`dsh-bilibili-viral`](https://github.com/nekonya77/dsh-bilibili-viral) | 榜单、AI 字幕、LLM 拆解、脚本、封面、看板 | 仅 macOS，不做 ASR | 分析 rubric 可借鉴，不可落地 |
| [`asr-polish`](https://github.com/angus-hu-gzy/asr-polish) | 批量字幕、关键词搜索、多 P/合集、队列、限速；无字幕走必剪云 ASR（音频上传） | 零依赖 Python | **可做批量转写对照**；不能当本地 ASR 源（会外传音频） |
| [`bilibili-video-analysis`](https://github.com/flan89/bilibili-video-analysis) | 单条/少量视频深度取数 + 5 套分析协议 | TS，需手工装 | 范围错配：不做时间窗筛选与批量；**没有本项目要求的结构化爆点输出**；可借证据分级设计 |
| [`bili-review`](https://github.com/frozentearz/bili-review) | 单视频字幕 + 弹幕 + 评论 + 总结 | 可用 | 单条深挖参考 |
| BibiGPT / bilibili-video-summary-agent | 单链接摘要 | SaaS / 单条 | 仅适合 ad hoc |
| 飞瓜数据 B站版 | 商业榜单与画像 | 付费 | 发现层可替代，不做逐字稿 |

### 3.2 结论：CLI + Skill

```text
SKILL.md        → 何时用、命令、schema 摘要、质量门禁
bili-radar CLI  → discover / fetch / analyze / report / auth / doctor
```

- CLI 负责**确定性**：限速、退避、缓存、断点续跑、结构校验、证据校验、聚合。
- Skill 负责**判断**：什么时候跑、按什么口径分析、结果怎么验收。
- 可选 DSH bundle 只是安装壳，不改变 CLI 契约。

### 3.3 为什么不是纯 Skill / 完整 App

| 纯 Skill | 完整 App |
| --- | --- |
| 无缓存退避，连打必吃 412 | 3 天变 3 周 |
| 批量部分失败不可恢复 | 需求未验证，界面会返工 |
| schema 与证据校验做不稳 | 账号、权限、部署是提前成本 |

### 3.4 数据层策略（Q5：混合可插拔）

自有 `discover` + `report`；`fetch` 定义 provider 接口。v0 只启用"匿名元数据 + 评论 + 弹幕 + 封面"链；字幕与 ASR provider 留接口到 v0.1。

### 3.5 语言与运行时（Q10：Python）

Python 3.9+；核心依赖标准库 + `requests`（本机已装 `requests`、`curl_cffi`）。并发与打包不如 Node，v0 不需要。

### 3.6 与 DSH 的关系

CLI 可独立使用；在 DSH 内由 Agent 读取任务书、写分析 JSON，再由 CLI 校验与聚合。**Agent 读取内容会发往宿主模型**，边界见 4.5。

---

## 4. 架构

### 4.1 分层

```text
调用方：人 / DSH Agent / 定时任务
   │
SKILL.md（触发条件、命令、schema、质量门禁）
   │
CLI：discover / fetch / analyze / report / auth / doctor
   │
请求治理（限速·退避·缓存·Cookie）｜校验（结构·证据）｜证据映射
   │
存储：运行目录（JSON/MD）+ 本地状态目录（Cookie、限额、证据映射）
```

### 4.2 命令与职责

| 命令 | 职责 | 关键参数 | 产出 |
| --- | --- | --- | --- |
| `discover` | 搜索 + 过滤 + 排名 + 覆盖度 | `--keyword`、`--days`、`--limit`、`--order`、`--filters`、`--exhaustive`、`--only-new` | `videos.json`（ranking + coverage） |
| `fetch` | 评论、弹幕、封面、证据映射 | `--comments-pages`、`--concurrency`、`--force` | `enrich/<bvid>.json`、`evidence/<bvid>.json` |
| `analyze` | 任务书、收集、两层校验 | `--emit-jobs`、`--collect`、`--backend agent\|api` | `analysis/jobs/<bvid>.md`、`analysis/<bvid>.json`、`rejected/` |
| `report` | 聚合与渲染 | `--format md,csv,jsonl` | `report.md`、`summary.csv`、`analysis.jsonl` |
| `auth` | 登录态（v0 不用） | `--qrcode`、`--sessdata` | `state/cookies.json`（不入库） |
| `doctor` | 环境自检 | — | 依赖、登录态、连通性、限额状态 |

### 4.3 运行目录与幂等

```text
data/runs/<run_id>/               # run_id = 20261126T201500-AI工具-<params8>
├── manifest.json                 # 参数、规则版本、schema/prompt 哈希、阶段状态
├── events.jsonl                  # 请求与校验事件
├── videos.json                   # ranking + coverage + 过滤统计
├── enrich/<bvid>.json            # 评论、弹幕、封面、stat
├── evidence/<bvid>.json          # 证据映射：E1 → 来源、sent_text、original_text、original_span、redactions
├── transcripts/<bvid>.json       # v0 为 source=none 占位；L2 用它判定有无文稿
├── analysis/jobs/<bvid>.md       # Agent 任务书（含可发送字段清单）
├── analysis/jobs/<bvid>.final.md # 最终业务输入：任务书 + 追加证据片段，唯一发送内容
├── analysis/<bvid>.json          # 通过两层校验
├── phase0-report.md              # Phase 0 报告（发现 + 时间窗）
├── report.md / summary.csv / analysis.jsonl  # 跨视频分析报告
├── rejected/<bvid>.json          # 校验失败的原样输出 + 原因
└── report.md / summary.csv / analysis.jsonl
```

幂等与恢复规则：

- `run_id` = 时间戳 + 参数短哈希 + 随机后缀，**同秒同参数也不会撞目录**；产物先写临时文件再原子替换；
- 每个阶段在 `manifest.json` 记录输入哈希（关键词/时间窗/过滤规则/素材哈希）；输入变了就重新执行，不沿用旧产物；
- 产物**先写临时文件再原子改名**，避免半截文件；
- 阶段成功的判定是"写入完成 + 校验通过"，不是"文件存在"；
- `analyze` 记录 prompt 与 schema 的哈希，换规则不会复用旧结果；
- `.gitignore` 待办：当前只有 `/.idea/`，提交首版前补 `data/`、`state/`、`__pycache__/`。

### 4.4 请求治理（单一处置表）

**以 Q16 预算为准，只保留这一张表**；其它章节不得再定义冲突规则。

| 情形 | 判定 | 动作 | 停止范围 | 恢复 |
| --- | --- | --- | --- | --- |
| 平台拦截：HTTP 412/429、业务码 `-412`/`-352` | 风控 | 尊 `Retry-After`；无则退避 60/180/300s 各一次 | 仍拦截 → **中止整条命令**（退出码 3），保存部分产物并写 `state/limits.json` | 次日或手动解除 |
| 普通瞬时：5xx、网络错误、非 JSON | 可重试 | 20/45/90s 退避，最多 3 次 | 仍失败 → 记该条 `failed`，继续下一条；累计 3 条 failed → 停止本命令 | 下次运行 |
| 单条不可用：`-404`/`62002`/`62004`/私有 | 不可用 | 不重试 | 仅该条 | 不恢复 |
| 日预算：300 请求 | 硬上限 | 达到即停 | 本命令 | 次日 |

- 并发固定 1（硬上限 2），限速 1.5–3s/请求 + 抖动；
- 限额与停止状态写 `state/limits.json`，**跨命令、跨运行共享**；拦截中止后当日不再请求，同日重启直接拒绝（退出码 3）；
- `--exhaustive` 同样受此预算约束，耗尽即 `partial`；
- 所有停止原因统一写入 `stop_reason`，其枚举与 `coverage` 的配对见 §4.8。

### 4.5 数据边界与凭据（Q13 = A）

**选定边界**：仅供个人研究、不公开分发；允许把完成本次分析所需的**最小文本片段**交给选定模型。

| 类别 | 处置 |
| --- | --- |
| 完整文稿、完整评论原文、弹幕全量、封面原图 | **只留本地**，不出机 |
| 用户标识（UP 名、mid、评论作者、uid、rpid 原值） | **只留本地**；发送前替换为匿名 ID |
| 可发送 | ① **句子级片段**（按 `。！？；\n` 切句，每句 ≤120 字；单视频 ≤8 句，单次 ≤40 句，总量 ≤4000 字）② 标题（≤200 字）③ 匿名证据 ID（`E1…`）④ 统计值 ⑤ 分析规则与 schema |
| 简介 | 按句发送，每句 ≤120 字；**不得整段发送** |
| 正文中的 `@用户名` | 发送前替换为 `@用户N`；URL 替换为 `[链接]` |
| 证据映射 `evidence/<bvid>.json` | 本地保存 `E-ID → 来源`（评论 rpid、弹幕序号+时间、字幕段 page+起止）；**不发送** |
| Cookie / SESSDATA | 只留 `state/`；不进仓库、不进报告、不进日志；v0 不使用 |

执行要求：

- `analyze --emit-jobs` 生成的任务书必须**列明可发送字段清单**（字段、单句上限、条数、总量）；
- 实际 prompt **按清单从素材生成**：只发送句子级片段与统计值，不发送整条评论、整段简介、完整文稿；
- **即使评论短于 200 字，也不得整条发送**——只发命中关键词的句子，命中不足时不补齐；长简介同样只发命中句；
- **防还原（按区间并集判定）**：生成 `.final.md` 后，对**同一条原始评论**汇总任务书与追加证据里的所有片段及其原文区间；区间并集若覆盖该评论全部有效字符，即判为可还原。处置：把该评论的所有片段替换为**一个** ≤40 字核心窗口（围绕首个关键词命中）；若评论本身 ≤40 字（窗口仍覆盖全文）则跳过并记 `skipped_reconstructable`；单句短评论（如"这个AI工具很好用"）直接跳过；
- **最终业务输入**以 `analysis/jobs/<bvid>.final.md` 为准：任务书与生成后追加的证据片段都算输入，验收直接检查该文件；
- 发送前去掉作者字段、`rpid`/`mid`，把 `@昵称` 替换为 `@用户N`；本地证据映射同时保存 `sent_text`、`original_text`、`original_span`、`redactions`；
- 报告与日志不得回显完整素材，也不得出现原始昵称；
- 模型输入按 [AC-4](./ACCEPTANCE-v0.md) 验收：短评论不整条、单句/多句均不可还原、长简介不整段、`@` 已脱敏；
- 若未来要求"任何原句不出机"，则只能改用本地模型，或只发送聚合统计（会失去引文级分析能力）。

### 4.6 风控预算与账号隔离

| 行为 | 风险 | 后果 |
| --- | --- | --- |
| 匿名低频 GET（搜索/详情/评论/弹幕） | 低 | 临时 412，IP 级 |
| 单日 >100 条视频 / 并发 >2（超出硬上限） | 中–高 | `-352`，恢复时间不由我们控制 |
| 下载音频走 ASR（v0.1） | 中 | 流量大、CDN 限速 |
| 任何写操作 | 高 | 直接违规，不做 |

账号隔离：若将来登录，用**正常使用过一段时间的次要账号**，不用主账号、不新注册小号（新号风控更严）；不换马甲规避 IP 风控。

### 4.7 过滤器配置（Q6）

`filters.json`（JSON，非 YAML）：

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `duration_s` | 30 / 7200 | 挡切片与超长合集（实测有 528 分钟多 P 合集） |
| `min_play` | 0 | 调用方按关键词热度设定 |
| `engagement.min_like_rate` | 0.005 | 分区差异大，宁松勿紧 |
| `partitions` | 空 | 空 = 不限 |
| `exclude_title_regex` | 广告、直播回放、直播录像、带货 | 搜索噪声主要来源 |
| `max_pages` | 2 | 分 P 超限视为合集 |
| `skip_seen` | true | **只复用产物，不改变入榜资格**（见 AC-1） |
| `only_new` | false | 显式开启才排除已分析视频 |
| `keyword_match` | search | 不做字面过滤（见 2.2） |

过滤必须可解释：`videos.json` 记录每条视频的保留/丢弃原因与计数。

### 4.8 覆盖度与排序质量（独立记录）

**排名（ranking）** 只保证"本次已取候选内的排序可回查"，不声称全站真值。

- 排序键：`play` 降序 → `pubdate` 降序 → `bvid` 升序（确定性，可复现）；
- 冻结：本次运行写入 `videos.json` 后不再受后续运行影响。

**覆盖度（coverage）** 与**停止原因（stop_reason）** 一起记录，枚举必须配对：

| coverage | stop_reason | 条件 |
| --- | --- | --- |
| `complete` | `natural_end` | 到达自然末页（返回条数 < `page_size` 或 `page == num_pages`）+ 各页成功 + `platform_truncated=false` + 所有候选入榜资格已判定 |
| `partial` | `limit_reached` | 默认模式取够 N 条后**主动提前停止** |
| `partial` | `budget_exhausted` | 日预算或单次预算耗尽 |
| `partial` | `page_failed` | 某一页失败（退避后仍失败） |
| `partial` | `page_incomplete` | 成功响应缺 `data`，或平台声明还有后续页但当前页为空/过短 |
| `partial` | `request_cap` | 达到单次请求上限 |
| `partial` | `platform_truncated` | 已到自然末页，但结果集触达平台上限（`numResults` ≥ 1000） |
| `partial` | `blocked` | 平台拦截重试耗尽，整条命令中止（退出码 3） |

- `platform_truncated` 同时是**独立布尔事实**：它可为 `true`，而 `stop_reason` 是 `limit_reached` 或 `page_failed`（两个事实都保留）；
- `page_incomplete` 与 `platform_truncated` 可同时为真。

- `stop_reason` 必须始终存在；`complete` 只允许配 `natural_end`；
- 默认模式（不翻到末页）落在 `partial/limit_reached`，这是正常行为，但报告必须按"已取候选"标注。

**排序质量（ordering）** 独立字段：

- 若下一页任一条 `play` 大于上一页最小 `play` → `ordering_anomaly=true`，记录页码；
- 出现异常时**按已保存的播放数整体重排**，并在报告注明；
- `ordering_anomaly` 与 `coverage` 互不替代：可以"完整但有异常"，也可以"部分且无异常"。

**展示标签**：

- `partial` → 报告写"**已取候选中的前 N**"；
- `complete` → 写"**本次查询全量候选中的前 N**"；
- N 一律是实际条数；不足 `limit` 时如实写 N 与过滤原因。

`--exhaustive` 会翻到末页，但仍受 4.4 的请求预算约束：预算耗尽即转 `partial`，不得为了完整而突破预算。

---

## 5. 数据契约

### 5.1 Video（discover 输出）

| 字段 | 说明 |
| --- | --- |
| `bvid` / `aid` | 主键 |
| `title` / `author` / `mid` | 标题与 UP（`author` 只留本地，发送时匿名化） |
| `pubdate_iso` / `duration_s` | 发布时间（Asia/Shanghai）、时长秒 |
| `play` / `like` / `coin` / `favorite` / `share` / `reply` / `danmaku` | 统计；`like` 搜索接口有，`coin/share` 由详情补 |
| `play_per_day` | 播放 / 发布天数，仅作辅助信号 |
| `tags` / `partition` | **来自搜索 `tag` 与 `typename`**；详情无顶层 tags，`tname` 可能为空 |
| `description` / `cover_url` | 简介与封面 |
| `relevance` | 标题/标签/简介命中情况，仅作信号 |
| `search` | 命中关键词、页码、页内位置 |
| `rank` | 本次运行内的播放排名 |

`videos.json` 顶层另有：`ranking`（排序键与冻结时间）、`coverage`（`complete/partial` + `stop_reason`）、`ordering`（`anomaly` + 页码）、`stats`（`pages_fetched`/`candidates`/`rejected`）。

### 5.2 Transcript（文稿，v0 为占位）

| 字段 | 说明 |
| --- | --- |
| `source` | `cc_subtitle`/`ai_subtitle`/`asr`/`other_subtitle`/`none` |
| `segments[]` | `{page, start, end, text}`，**带分 P** |
| `chars` / `coverage` | 字数、覆盖率 |
| `warnings[]` | 需要登录、ASR 可能有错字等 |
| `pages[]` | 每个分 P 的来源与覆盖情况 |

v0 恒为 `source=none`（附原因）；v0.1 起填充。

### 5.3 Analysis（单条结论）

字段按三个维度组织：**结论类型**、**证据来源**、**验证状态**。

| 区块 | 字段 | 说明 |
| --- | --- | --- |
| 元信息 | `bvid` / `meta` / `evidence_level` | 数据来源与等级 |
| 内容结构 | `structure[]`、`hook` | 只有文稿才能填；**无文稿时 `structure=[]`、`hook=null`** |
| 结论 | `highlights[]` | 每条带 `claim_type` + `evidence_source` + `verification` + `evidence_id` + `quote` |
| 传播假设 | `virality` | `status="hypothesis"`，永远不计入已验证统计 |
| 评分 | `scores` | 未观察维度为 `null`，禁止用 0 占位；无文稿时 `hook`/`structure` 必须为 `null` |
| 校验痕迹 | `match` | L2 写入：`exact` / `normalized`；模型输出不需要提供 |
| 追溯 | `provenance` | 后端、模型、生成时间、schema/prompt 哈希 |

枚举：

- `claim_type`：`title_claim`（包装层）、`audience_reaction`（观众层）、`transcript_observation`（内容层）
- `evidence_source`：`title`/`description`/`cover`/`comment`/`danmaku`/`transcript`
- `verification`：`verified`/`unverifiable`/`failed`

完整约束见 [schema](../schemas/analysis.schema.json)。

### 5.4 校验分层：结构校验 vs 证据校验

| 层 | 位置 | 检查内容 | 失败处理 |
| --- | --- | --- | --- |
| L1 结构校验 | 命令行 + schema | 必填字段、类型、枚举、取值范围；`structure=[]` 与 `scores.*=null` 合法 | 拒绝，进 `rejected/` |
| L2 证据校验 | 命令行 | 引文命中、结论类型与来源匹配、锚点合规、证据范围 | 拒收该条结论；整条无有效结论则标 `insufficient_material` |
| L3 统计 | report | 只汇总 `verified` 结论 | 未通过的不进均值与计数 |

关键规则：

1. **缺失 `evidence_source` 由 schema 拒绝**（结构问题）；
2. **字段齐全但引文不匹配，通过结构校验、在证据校验失败**，并排除出统计（这是两层分离的意义）；
3. 匹配分 `exact` / `normalized`（空白、全半角、标点、大小写）；L2 必须在结论上写入 `match`（`exact`/`normalized`），`normalized` 命中后**从原素材回填 `quote`**，保留原始措辞；
4. 模型认为原文有转写错误时，`correction` 另存、标明依据，**不参与匹配、不替换 `quote`**；
5. 归一化命中不等于"ASR 有错字"，两者不得混为一谈；
6. **有无文稿以本地 `transcripts/<bvid>.json` 为准**：L2 读取实际 `source` 与可用 `segments`；本地无文稿时 `evidence_level` 不得为 `transcript`，且 `hook=null`、`structure=[]`、`scores.hook=null`、`scores.structure=null`；违反者**整份拒绝**，分数不进入报告；
7. **时间锚点由 L2 核对**：`transcript_observation` 的 `time_anchor` 必须满足 page 存在于分 P、`0 ≤ start_s ≤ end_s ≤ 该 P 时长`、引文出现在该区间内的字幕段；弹幕类结论的锚点必须与该弹幕自身时间一致（±1s）；`title_claim` 与评论类 `audience_reaction` 不得带时间锚点；
8. **仅标题结论也保存产物**：有 verified 标题结论即写分析文件并计入标题公式统计，但不满足 A4 的非标题门槛；
9. **统计只计 `verified`**：`failed`/`unverifiable` 不进计数与均值；进入统计的引文必须 100% 可回查；
10. **脱敏回查**：模型引文先与本地 `sent_text` 命中，再按 `redactions` 逆映射并核对 `original_span`；本地保存 `evidence_id → sent_text / original_text / original_span / redactions`，原始昵称与映射不发送、不写报告。

### 5.5 `verified` 的含义与证据范围

`verified` 只表示**引文可回查且结论未越出该证据能支持的范围**，不表示结论为真。范围约束：

| claim_type | 允许的来源 | 能支持 | 不能支持 |
| --- | --- | --- | --- |
| `title_claim` | title / cover / description | "标题/封面包含这些文字与结构" | "前 3 秒如何留人"（需文稿） |
| `audience_reaction` | comment / danmaku | "有位观众这样说"、"第 8 秒出现了这条弹幕" | "多数观众认为"、"视频第 8 秒发生反转" |
| `transcript_observation` | transcript（必须带 `time_anchor`） | "该片段出现了这段内容" | 传播原因、观众整体态度 |

- 单条热评**不能**推断整体比例或传播原因；需要比例时必须显式抽样统计并给出样本量；
- 弹幕自带时间位置，可支持"某时刻出现该反应"（例如"第 8 秒出现了这条弹幕"），但不能替代内容证据；
- **只有标题结论的视频仍保存产物并进入标题公式统计，但不满足 A4 的非标题门槛**；
- `why` 与 `virality` 是分析者解释，天然属于假设，不进入 `verified` 统计。

### 5.6 Report（跨视频）

固定结构：

1. 速读卡（覆盖度标签、候选数、有效样本数 n、成本）；
2. 榜单表（排名、播放、互动率、结论类型分布）；
3. 跨视频观察（题材/标题公式频次、热评主题、弹幕时间分布），只写"本次样本中观察到"；**标题类统计与非标题类统计分开呈现**（标题统计的 n 可以大于 A4 的 n）；
4. 逐条卡片（证据等级、已验证结论、假设、缺口）；
5. 证据附录（引文 + 证据 ID + 时间锚点）；
6. 数据质量（`failed`/`unverifiable` 计数、覆盖度、排序异常）；
7. 方法与局限（v0 无文稿、无历史基线）。

代码负责统计，模型负责叙述；平均值只对非 `null` 计算并显示 n。

---

## 6. 路线图

| 阶段 | 时间（估算） | 交付物 | 验收 |
| --- | --- | --- | --- |
| **Phase 0 可行性** | 0.5 天 | 匿名跑通「AI工具 × 近 30 天 × Top 10」；同参数双时间窗复验；请求预算实测 | 报告能给出 ranking + coverage；无风控事故 |
| **Phase 1 薄 CLI** | 2 天 | discover/fetch/analyze/report；schema 与测试向量；运行目录与原子写 | A1、A2、A3 |
| **Phase 2 结论与报告** | 1–2 天 | 两层校验；证据映射；覆盖度/排序质量；报告 | A4–A7 |
| **v0.1 文稿能力** | 2–3 天 | 本地 ASR provider（音频获取方式、单条最长时长、分 P 策略、失败标准）；文稿级分析 | 恢复"≥7 条有文稿" + 文稿级抽检 |
| **Phase 3 可选** | 视需要 | DSH bundle、定时任务、面板、多关键词 | 另行定义 |

- 时间都是**估算**，Phase 0 的接口复验结果可能改变后续工作量；
- v0.1 的 ASR 细节：优先 audio-only 下载（匿名可用性待验），单条默认上限 30 分钟，分 P 默认只处理 P1（最多 3 P），失败（下载失败/超时/字符过少）标 `metadata_only` 并注明原因；本机 3080 Ti 16G 可跑 faster-whisper medium；
- 路线图不承诺"四天完成"，只承诺阶段顺序与验收口径。

---

## 7. 风险与对策

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| 412 / -352 | 整批失败、IP 受限 | 4.4 单一处置表；跨命令限额；不规避 |
| 榜单不完整被当成全站 Top | 结论被误读 | 排名与覆盖度分列；`partial` 强制改标签 |
| 无文稿导致结论泛化 | 报告像总结、没有真爆点 | 证据分层与范围约束；A7 禁止清单；v0.1 补文稿 |
| 引文不匹配仍入库 | 结论不可信 | 两层校验；`normalized` 回填；未验证不进统计 |
| 证据越界（热评推整体） | 结论被放大 | 5.5 范围表；报告标样本量 |
| 模型推测写成事实 | 误导 | `virality.status=hypothesis`；假设单列 |
| 数据外发超范围 | 隐私 | 4.5 可发送清单；任务书显式列明；完整素材不出机 |
| 成本（启用 API 后） | 单次几十元 | v0 零成本；启用后设字符上限与小样本 |
| 版权与 ToS | 数据不可分发 | 仅本地个人研究；报告只引短句 |
| 接口漂移 | 半年后失效 | 接口集中在 `http.py`；保留原始响应 |
| 运行目录被误提交 | Cookie/素材入库 | 首版前补 `.gitignore`（`data/`、`state/`） |

---

## 8. 澄清事项与结论

### 8.1 Q1–Q18（已全部拍板）

| # | 问题 | 结论 |
| --- | --- | --- |
| Q1 | 默认时间窗 | 近 30 天，可参数覆盖 |
| Q2 | 登录态 | v0 不登录；将来用养过的次要老号扫码 |
| Q3 | LLM 执行方 | 两者都支持，默认 Agent |
| Q4 | 交付形态 | CLI + SKILL.md |
| Q5 | 数据层 | 混合可插拔 |
| Q6 | 过滤特征 | 时长、最低播放、互动率、分区、排除广告/带货/直播回放、排除多 P 合集、跳过已分析；不含 UP 粉丝量与标题字面过滤 |
| Q7 | 下游用途 | 六项全要；"脚本/文案改写"依赖文稿，v0 不交付 |
| Q8 | 运行频率 | 按需手动 |
| Q9 | 规模 | 单关键词 Top 10 |
| Q10 | 语言 | Python 3.9+ |
| Q11 | 存储 | 运行目录 + JSON/Markdown |
| Q12 | 增强信号 | 热评 + 弹幕峰值 + 封面；v0 不做 ASR/OCR |
| Q13 | 数据边界 | **A：仅本地个人研究、不公开分发；允许把分析必需的最小文本片段交给选定模型**；完整文稿/评论/用户标识留在本地 |
| Q14 | 成本上限 | 0 元，只用 Agent |
| Q15 | 验收标准 | 无文稿版 A1–A7 |
| Q16 | 请求预算 | 1.5–3s/请求、并发 1、单次 ≤20 条、日 ≤300 请求 |
| Q17 | 无文稿矛盾 | v0 无文稿，v0.1 补本地 ASR |
| Q18 | 首个关键词 | AI工具 |

### 8.2 评审补充规则（R1–R6，已并入正文）

| 编号 | 规则 | 落地位置 |
| --- | --- | --- |
| R1 | 覆盖度与排序质量分别记录；`complete` 需自然末页 + 各页成功 + 无平台截断 + 资格已定；逆序单独记 `ordering_anomaly` 并按已保存播放数重排 | §4.8、AC-1 |
| R2 | 结构校验与证据校验分离；`structure=[]`、`scores.*=null` 合法；缺 `evidence_source` 由 schema 拒绝；引文失配通过结构校验、在证据校验失败并排除统计；归一化命中后回填原文 | §5.4、AC-2、schema 向量 |
| R3 | `verified` 只表示可回查且未越出证据范围；热评只支持"这位观众这样说"，弹幕可支持"某时刻出现该反应"，内容结论需文稿证据 | §5.5、AC-3 |
| R4 | 模型输入只发送句子级片段：单句 ≤120 字、单视频 ≤8 句、单次 ≤40 句、总量 ≤4000 字；短评论不整条、长简介不整段、`@昵称` 脱敏；**同一评论的发送区间并集不得覆盖全文**（覆盖则收敛为单个 ≤40 窗口或跳过）；断言读 `.final.md` 最终输入 | §4.5、AC-4 |
| R5 | `coverage` 与 `stop_reason` 成对：`complete/natural_end`；`partial/limit_reached`、`budget_exhausted`、`page_failed`、`page_incomplete`、`request_cap`、`platform_truncated`、`blocked`；`platform_truncated` 另作独立事实字段 | §4.8、AC-1 |
| R6 | 有无文稿以本地 `transcripts/<bvid>.json` 为准；无文稿时 `hook=null`、`structure=[]`、hook/structure 分为 `null`；仅标题结论保存产物计入标题统计、不计 A4 | §5.4、AC-2 |
| R7 | 脱敏回查：引文先与 `sent_text` 命中，再按 `redactions` 逆映射回原文并核对 `original_span`；映射留本地、不入报告 | §5.4、AC-2 |

---

## 9. 决策记录

| 日期 | 编号 | 决策 | 理由 |
| --- | --- | --- | --- |
| 11-24 | D1 | CLI + Skill，不做纯 Skill 或完整 App | 限速与批量必须由代码治理 |
| 11-24 | D2 | 爆点分"内容观察"与"传播假设"两层 | 防止把动因写成事实 |
| 11-24 | D3 | 每条结论必须有可回查引文；无证据标 `metadata_only` | 可回查是底线 |
| 11-24 | D4 | 不采用 `bilibili-video-analysis` 作主方案 | 范围错配 |
| 11-24 | D5 | 关键词不做字面硬过滤 | 实测会筛掉播放第一 |
| 11-24 | D6–D12 | 时间窗 30 天、双后端、CLI+Skill、混合数据层、只读策略、v0 不登录、默认预算 | 见 Q1–Q5/Q16 |
| 11-25 | D13–D24 | 过滤七件套、六项用途、按需、Top10、Python、运行目录、增强三项、仅本地、零成本、A1–A7、关键词 AI工具、v0 无文稿 v0.1 ASR | 见 Q6–Q18 |
| 11-26 | D25 | 数据边界取 Q13=A：最小短引文可出机，完整素材与用户标识留本地 | 兼顾现有 Agent 与隐私 |
| 11-26 | D26 | 排名与覆盖度分离；`partial` 强制改标签；`--exhaustive` 受预算约束 | 单页推断不能证明完整性 |
| 11-26 | D27 | 结构校验与证据校验分层；归一化命中回填原文；ASR 校订另存 | 防止"warning 放行"与改写原文 |
| 11-26 | D28 | `verified` 限定证据范围；热评不推整体、弹幕不替内容 | 引文命中不等于结论成立 |
| 11-26 | D29 | `skip_seen` 只复用产物，不改变入榜资格；`--only-new` 显式排除 | 缓存状态不应改变榜单含义 |
| 11-26 | D30 | schema 允许空结构与 `null` 评分，随带测试向量 | 让"未观察"可表达、可验收 |
| 11-26 | D31 | 决策来源补记：Q1–Q18 的澄清发生在 11-25 会话，归档只到 11-24 18:03 | 避免把未归档内容当归档证据 |
| 11-26 | D32 | 模型输入边界具体化：句子级片段、120 字/句、单视频 8 句、单次 40 句、总量 4000 字、`@` 脱敏 | 让 Q13=A 可验收，避免整条评论外发 |
| 11-26 | D33 | `coverage` 与 `stop_reason` 统一配对，新增 `natural_end` 与 `limit_reached` | "完整取完"与"主动提前停止"语义不同 |
| 11-26 | D34 | 无文稿约束改由 L2 强制，schema 保留空结构与 `null` 评分 | 跨字段约束放在证据层更可测 |
| 11-26 | D35 | `match` 由 L2 写入（`exact`/`normalized`），归一化命中回填原文 | 让匹配方式可审计 |
| 11-26 | D36 | 仅标题结论保存产物、计入标题统计、不计 A4 | 区分"有产物"与"有非标题证据" |
| 11-26 | D37 | A1/A2/A6 配可核验 fixture 与运行记录 | 验收不能靠口头声明 |
| 11-26 | D38 | 防还原按同一评论的发送区间并集判定；覆盖全文则收敛为单个 ≤40 字窗口，仍覆盖则跳过并记 `skipped_reconstructable` | 重叠片段直接拼接会重复字符，拼接比对查不出来 |
| 11-26 | D39 | 最终业务输入以 `analysis/jobs/<bvid>.final.md` 为准 | 生成后追加的证据也属于发送内容 |
| 11-26 | D40 | 有无文稿以本地 `transcripts/<bvid>.json` 为准 | 模型自报不可信 |
| 11-26 | D41 | 脱敏回查先对 `sent_text` 命中，再按 `redactions` 逆映射 | 模型看不到原始昵称 |
| 11-26 | D42 | A6 用"扣除 Agent 等待后的耗时"验收，零调用指 CLI 发起的外部模型 API 调用次数 | 总耗时与等待耗时分开记录 |
| 11-27 | D43 | 入榜资格默认点赞率 0.005；逐条校验 `pubdate`（缺失/越窗记原因） | 与设计一致，且拦截平台返回的越窗条目 |
| 11-27 | D44 | 覆盖度区分 `page_incomplete`；`platform_truncated` 改为独立事实，可与实际停止原因并存 | 短页/空页/缺 data 不等于自然末页 |
| 11-27 | D45 | 拦截重试耗尽中止整条命令（退出码 3），限额与停止状态跨运行共享 | 避免 429 后继续探测、耗尽预算 |
| 11-27 | D46 | `run_id` 加随机后缀并原子写 | 同秒同参双运行互不覆盖 |

---

## 10. 参考资料

- 早期方案讨论（本机归档）（时间范围至 2026-11-24 18:03）
- [验收用例](./ACCEPTANCE-v0.md) · [运行 fixture](./fixtures/runtime-fixtures.json) · [分析 schema](../schemas/analysis.schema.json) · [测试向量](../schemas/vectors/)
- B站搜索：`/x/web-interface/search/type`；详情：`/x/web-interface/view`；播放：`/x/player/wbi/v2`
- [`dsh-bili-watch`](https://github.com/Sacredbluedragon/dsh-bili-watch) · [`asr-polish`](https://github.com/angus-hu-gzy/asr-polish) · [`dsh-bilibili-viral`](https://github.com/nekonya77/dsh-bilibili-viral) · [`bilibili-video-analysis`](https://github.com/flan89/bilibili-video-analysis)

---

## 附录 A：分析 JSON 示例（结构示意）

> meta 取自归档脱敏快照（`play/like/pubdate` 以 `/view` 为准）；**引文、证据 ID 为模拟值**，仅用于展示字段形状；真实运行时由本地证据映射回填。

```json
{
  "bvid": "BV1624BD3A64",
  "meta": {
    "title": "视频样本 D3A64",
    "author": "样本作者 7eef1",
    "pubdate": "2026-10-31 18:00",
    "duration_s": 356,
    "play": 688819,
    "like": 14833,
    "coin": 170,
    "favorite": 4149,
    "share": 95,
    "reply": 262,
    "danmaku": 219,
    "url": "https://www.bilibili.com/video/BV1624BD3A64"
  },
  "evidence_level": "comments",
  "structure": [],
  "hook": null,
  "highlights": [
    {
      "claim_type": "audience_reaction",
      "evidence_source": "comment",
      "verification": "verified",
      "evidence_id": "E1",
      "quote": "找不到信息就喜欢瞎编",
      "type": "insight",
      "strength": 3,
      "why": "评论直接点出槽点；只能支持“这位观众这样说”"
    }
  ],
  "virality": {
    "status": "hypothesis",
    "title_formula": "否定式断言 + 普遍痛点",
    "emotion": ["curiosity", "frustration"],
    "audience": "对 AI 输出质量不满的效率工具用户",
    "share_reason": "推测：说出共同体验，评论区容易补充吐槽"
  },
  "scores": { "hook": null, "structure": null, "evidence": 5, "emotion": 6 },
  "risks": ["无文稿，内容层结论未经逐句验证"],
  "provenance": { "backend": "agent", "model": "deepseek-flash", "generated_at": "2026-11-26T20:00:00+0800" }
}
```

## 附录 B：术语

| 术语 | 含义 |
| --- | --- |
| 覆盖度 coverage | 候选是否取到平台返回的自然末页；与排名质量独立 |
| 排序异常 ordering_anomaly | 跨页播放数出现逆序；按已保存播放数重排 |
| 结论类型 claim_type | 标题包装 / 观众反应 / 视频内容，三者证据范围不同 |
| 证据来源 evidence_source | 引文来自标题、封面、评论、弹幕还是文稿 |
| 验证状态 verification | verified（可回查且未越界）/ unverifiable（假设）/ failed（失配） |
| evidence_id | 本地匿名证据编号，映射到 rpid、弹幕序号或字幕段 |
| 归一化匹配 | 忽略空白/全半角/标点/大小写后命中；命中后回填原文 |
