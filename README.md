# bili-radar

B站热门视频爆点分析工具。当前处于 **Phase 0**：匿名跑通「关键词 × 时间窗 × Top N」的发现链路，验证排序、覆盖度与时间窗参数。

设计文档见 [docs/DESIGN-v0.md](docs/DESIGN-v0.md)，验收用例见 [docs/ACCEPTANCE-v0.md](docs/ACCEPTANCE-v0.md)。

## 快速开始

```bash
python -m pip install -e .
python -m bili_radar phase0 --keyword "AI工具" --days 30 --limit 10
python -m bili_radar fetch --run-dir latest --limit 10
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
- `acceptance.csv`：逐条验收表（九项元数据、评论/弹幕状态、schema 校验）
- `enrich/<bvid>.json`：详情、评论、弹幕统计、封面路径
- `transcripts/<bvid>.json`：v0 为 `source=none` 的占位
- `covers/<bvid>.jpg`
- `evidence/<bvid>.json`：E-ID → 已发送片段 / 本地原文 / 脱敏映射
- `analysis/jobs/<bvid>.final.md`：最终发送给模型的业务输入
- `analysis/<bvid>.json`：通过 L1 结构校验与 L2 证据校验的分析
- `rejected/<bvid>.json`：校验失败的原样输出与原因
- `events.jsonl`：请求级事件

Phase 0 的实际结果见 [docs/PHASE0-RESULT.md](docs/PHASE0-RESULT.md)。

## 边界

- 只读、低频、不规避风控；默认 1.8–3 秒/请求、日预算 300 次。
- v0 不登录、不做 ASR：只使用匿名可用的元数据、评论与弹幕。
- 仅本地个人研究，不公开分发完整素材。参见设计文档 §2.4、§4.5。
