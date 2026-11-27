# bili-radar

B站热门视频爆点分析工具。当前处于 **Phase 0**：匿名跑通「关键词 × 时间窗 × Top N」的发现链路，验证排序、覆盖度与时间窗参数。

设计文档见 [docs/DESIGN-v0.md](docs/DESIGN-v0.md)，验收用例见 [docs/ACCEPTANCE-v0.md](docs/ACCEPTANCE-v0.md)。

## 快速开始

```bash
python -m pip install -e .
python -m bili_radar phase0 --keyword "AI工具" --days 30 --limit 10
```

产物在 `data/runs/<run_id>/`：

- `videos.json`：排名与覆盖度
- `phase0.json`：时间窗复验与请求预算
- `report.md`：Phase 0 报告
- `events.jsonl`：请求级事件

Phase 0 的实际结果见 [docs/PHASE0-RESULT.md](docs/PHASE0-RESULT.md)。

## 边界

- 只读、低频、不规避风控；默认 1.8–3 秒/请求、日预算 300 次。
- v0 不登录、不做 ASR：只使用匿名可用的元数据、评论与弹幕。
- 仅本地个人研究，不公开分发完整素材。参见设计文档 §2.4、§4.5。
