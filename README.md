# bili-radar

B站热门视频爆点分析工具。Phase 0/1/2 已签收（发现 → 采集 → 分析 → 报告），Phase 3 本地 Web GUI 首版 W1–W4 已签收：任务创建、后台执行、Agent 交接、报告与选题均已可用。

设计文档见 [docs/DESIGN-v0.md](docs/DESIGN-v0.md)，验收用例见 [docs/ACCEPTANCE-v0.md](docs/ACCEPTANCE-v0.md)，阶段记录见 `docs/PHASE*-ACCEPTANCE.md`。

## 开发与贡献

日常使用可直接启动下方的 Web GUI。修改源码时请先看 [工程规范与验收](docs/engineering-standards.md)。在根目录运行 `pnpm check` 做离线检查，修改前端后用 `pnpm static:sync` 更新随包静态资源。提交使用 Conventional Commits。

[项目知识与复核记录](docs/project-knowledge.md) · [Agent 入口](AGENTS.md) · [第三方材料与许可](THIRD_PARTY_NOTICES.md)

## Web GUI（本地研究工作台）

```bash
python -m pip install -e '.[web]'
bili-radar web
```

打开终端输出的本地地址（带 token）。工作台包含：

- **研究任务**：新建关键词/排行榜研究，查看历史运行与下一步建议；
- **运行详情**：查看进度、视频列表和质量检查项；
- **复核中心**：文稿、证据、语言/质量人工复核与 A8-L；
- **Agent 交接**：生成任务书、收集校验、生成报告、维护选题清单和导出。

界面内的“使用说明”提供流程和术语表；体验改版记录见 [docs/WEB-GUI-UX.md](docs/WEB-GUI-UX.md)，验收基线见 [docs/WEB-GUI-W4.md](docs/WEB-GUI-W4.md)。

## Web GUI 入口（历史说明）

```bash
python -m pip install -e '.[web]'
bili-radar web
```

W1 只读浏览历史运行、视频、文稿证据和报告，不会写入运行目录；A8-L 为 W2 接入。安装、页面和前端开发见 [docs/WEB-GUI-W1.md](docs/WEB-GUI-W1.md)。

## Web GUI W2（文稿 / 复核 / A8-L）

W2 在 W1 只读工作台上增加本地音频、分 P 文稿定位、证据回查、语言/质量复核和 A8-L 计算。复核数据写入 `data/gui/<run_id>/`，不修改运行目录。

```bash
bili-radar web
# 在运行详情打开“复核中心”
# M4 归档可点击“导入 M4 归档”，复现 A8-L 4/5
bili-radar metrics --run-dir <run_dir> --gui-dir data/gui
```

详细说明见 [docs/WEB-GUI-W2.md](docs/WEB-GUI-W2.md)。

## 快速开始

```bash
python -m pip install -e .
python -m bili_radar phase0 --keyword "AI工具" --days 30 --limit 10
python -m bili_radar fetch --run-dir latest --limit 10

# v0.1：继承已有榜单，补音频与文稿（需要本地 ASR 环境，见下）
python -m bili_radar transcribe --source-run latest --limit 10

python -m bili_radar analyze --run-dir latest --emit-jobs
# 让 Agent 读取 analysis/jobs/<bvid>.final.md，把结果写到 analysis/out/<bvid>.json
python -m bili_radar analyze --run-dir latest --collect
python -m bili_radar report --run-dir latest
```

产物在 `data/runs/<run_id>/`：

- `videos.json`：排名与覆盖度
- `phase0.json`：时间窗复验与请求预算
- `phase0-report.md`：Phase 0 报告
- `report.md`：跨视频分析报告
- `summary.csv` / `analysis.jsonl`：分析结果导出
- `acceptance.csv`：逐条验收表（九项元数据、评论/弹幕/文稿状态、schema 校验）
- `enrich/<bvid>.json`：详情、评论、弹幕统计、封面路径
- `audio/<bvid>-p<N>.m4a`：本地音频（只留本机）
- `transcripts/<bvid>.json`：v0.1 为本地 ASR 的分 P 文稿；失败时为 `metadata_only` 并注明原因
- `covers/<bvid>.jpg`
- `evidence/<bvid>.json`：E-ID → 已发送片段 / 本地原文 / 脱敏映射
- `analysis/jobs/<bvid>.final.md`：最终发送给模型的业务输入
- `analysis/<bvid>.json`：通过 L1 结构校验与 L2 证据校验的分析
- `rejected/<bvid>.json`：校验失败的原样输出与原因
- `events.jsonl`：请求级事件

Phase 0 的实际结果见 [docs/PHASE0-RESULT.md](docs/PHASE0-RESULT.md)；v0.1 的范围与环境见 [docs/PHASE-V01-PLAN.md](docs/PHASE-V01-PLAN.md)。

## 本地 ASR 环境（v0.1）

`transcribe` 依赖独立 venv，主 CLI 本身不需要 torch/ctranslate2：

```bash
python -m venv data/asr-venv --system-site-packages
data/asr-venv/Scripts/python.exe -m pip install faster-whisper nvidia-cublas-cu12 nvidia-cuda-runtime-cu12
```

- 默认 `medium` + CUDA `int8_float16`，CUDA 不可用时自动退 CPU `int8`；
- 单条上限 60 分钟，分 P 默认只处理 P1（最多 3 P）；
- 模型缓存在 `data/hf-cache`，音频与文稿均不提交仓库。

## 边界

- 只读、低频、不规避风控；默认 1.8–3 秒/请求、日预算 300 次。
- v0 不登录、不做 ASR：只使用匿名可用的元数据、评论与弹幕；v0.1 用**本地** ASR 补文稿，音频不出机。
- 发给模型的只有句子级短片段（≤120 字/条、≤8 条/视频、≤40 条/次、≤4000 字），完整素材与用户标识留本地。
- 仅本地个人研究，不公开分发完整素材。参见设计文档 §2.4、§4.5、附录 C。
