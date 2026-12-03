# v0.1 文稿能力启动记录（本地 ASR）

> 状态：**v0.1 已按本次冻结 Top 10 签收**（2026-12-01）。累计修复 A8 按有效文段/区间并集判定、报告与 CSV 同源、任务书锚点核对、脱敏后本地原句复核、停止传播，以及按完整任务书的防还原（缺字符充分条件）、“不通过不写出”、空批次与批次 ID 统计；签收后跟进“换稿未收集”P2，见 [PHASE-V01-ACCEPTANCE.md](./PHASE-V01-ACCEPTANCE.md) §7。
> 基线：Phase 2 已签收，HEAD `bdd3076`；冻结运行 `archive-e3e6c9e7b9` 未改动。

- 日期：2026-11-29
- 目标：给冻结榜单补本地文稿，让爆点结论能回查到「分 P + 时间区间 + 原句」。

## 1. 范围

| # | 交付 | 说明 |
|---|---|---|
| 1 | 匿名音频探测 | `playurl(wbi)` → dash 音轨 → CDN 下载，实测可跑通 |
| 2 | `transcribe` 命令 | 新建运行、继承冻结榜单（复制 `videos.json` + `enrich/`），只新增 `audio/` 与 `transcripts/` |
| 3 | 本地 ASR | 独立 venv 里跑 faster-whisper medium（CUDA `int8_float16`，失败退 CPU `int8`）；主 CLI 只做编排 |
| 4 | 文稿契约 | `transcripts/<bvid>.json`：`source=asr`、`segments[{page,start,end,text}]`、`chars`、`coverage`、`pages[]`、`warnings` |
| 5 | 证据入册 | 文稿片段进 `evidence/<bvid>.json`（带 `page/start_s/end_s`），仍只发送 ≤8 条、每条 ≤120 字短片段 |
| 6 | 文稿级分析 | 任务书切换到文稿模式：允许 `hook`/`structure`，`transcript_observation` 必须带时间锚点 |
| 7 | 报告 | 新增 A8 文稿覆盖、逐条字数/覆盖率、文稿失败原因、时间锚点附录 |

**不做**：站内字幕、OCR、多人声分离、说话人标注、完整文稿外发。

## 2. 硬边界（沿用 Q13）

- 音频、完整文稿、置信度只留本地；`data/` 已 gitignore，不提交。
- 只向模型发送句子级片段：每视频 ≤8 条、每条 ≤120 字、单次 ≤40 条、总量 ≤4000 字。
- 任务书与最终输入 `analysis/jobs/<bvid>.final.md` 不得出现完整文稿（121 字滑窗检查）。
- 报告/JSONL 不出现昵称、URL、rpid；证据映射留本地。

## 3. 运行参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--max-minutes` | 60 | 单条时长上限；超出记 `metadata_only(duration_over_limit)` |
| `--max-pages` | 1 | 分 P 默认只处理 P1；上限 3 |
| `--model` | medium | faster-whisper；本机 3080 Ti 16G 实测可用 |
| `--device` | auto | CUDA 不可用时自动退 CPU |
| `--min-chars` / `--min-coverage` | 200 / 0.5 | A8 达标阈值 |
| 失败归因 | — | `duration_over_limit` / `download_failed` / `timeout` / `too_few_chars` / `asr_failed` |

## 4. 验收口径

### A8 文稿覆盖（本阶段新增）

- 分母固定冻结榜单 **N=10**（与 A4 同规则，不因失败改变分母）。
- 计入「达标文稿」：`source=asr` 且 `chars≥200` 且 `coverage≥0.5`。
- 通过线：**≥7/10**；未达标逐条给原因，不伪造、不用标题代替文稿。

### 文稿级抽检

抽 3 条视频（长/中/短），每条抽 2 条 `transcript_observation` + 2 个未进入分析的文段，逐项核对：

1. `quote` 是时间锚点对应文稿片段的连续子串；
2. 锚点 `page/start_s/end_s` 落在该片段区间内，且该时刻有语音（ffmpeg 抽波形验证非静音）；
3. 报告/JSONL 的引文与时间锚点与本地一致；
4. `final.md` 只含短片段（无完整文稿、无 121 字连续窗口）。

### 既有验收不回退

A1/A2/A3/A4/A5/A7 沿用 Phase 1/2 口径；A6 因本运行继承榜单、无 discover/fetch 执行记录，显示「无法判定」，本阶段不以 A6 验收，也不修改 A6 规则。

## 5. 风险与对策

| 风险 | 对策 |
|---|---|
| ASR 错字（专有名词/口音） | 以本地稿件为准；报告标注；抽检覆盖低置信段；`avg_logprob` 留本地供复核 |
| 匿名音频只对本次 10 条验证 | 失败按 `metadata_only` 记原因并计入报告，不降低分母 |
| CUDA 依赖（cuBLAS 12） | 独立 venv + `os.add_dll_directory`；失败自动退 CPU |
| 磁盘 | 音频约 75MB、WAV 转写后即删；模型缓存在 `data/hf-cache` |
| 重分析 | 旧运行不动；新运行独立出 10 份分析，Agent 执行、0 成本 |

## 6. 本机实测环境

- Python 3.14.5（唯一解释器）；ASR 依赖装在 `data/asr-venv`（`--system-site-packages`，gitignore）。
- `ctranslate2 4.9.1`（自带 cudnn64_9）+ `nvidia-cublas-cu12 12.9.2.10` + `nvidia-cuda-runtime-cu12`。
- RTX 3080 Ti Laptop 16G，驱动 596.49；ffmpeg 8.1。
- 35s 试点：取音频 3.0s、ASR 12.9s（含模型加载），CUDA `int8_float16`。
