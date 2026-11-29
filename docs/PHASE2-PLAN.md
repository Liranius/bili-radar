# Phase 2 启动记录（A4–A7）

> 状态：**Phase 2 已签收**（A6 24.786 秒；A4 9/10；A5/A7 达标；冻结运行历史 A6 无法判定）。

- 日期：2026-11-28
- Phase 1 提交：`49a3dea feat: Phase 1 发现/采集/分析/报告与验收`
- 冻结运行：`archive-e3e6c9e7b9`

## 目标

Phase 2 按设计验收 A4–A7：

| 项 | 要求 |
|---|---|
| A4 | 非标题证据覆盖达标，引文 100% 可回查 |
| A5 | 无依据结论不进入统计 |
| A6 | 扣除 Agent 等待后 ≤300 秒，CLI 外部模型调用 0，成本 0 |
| A7 | 报告不出现 v0 无依据表述 |

## 当前状态

| 项 | 实测 | 结论 |
|---|---|---|
| A4 | 9/10 条有非标题 verified 结论；26 条引文全部经 L2 回查 | 达标 |
| A5 | 10 份分析、0 条 rejected；`failed`/`unverifiable` 未进入统计 | 达标 |
| A6 | 历史冻结运行缺执行记录，无法判定；新运行净耗时 24.8 秒、等待 4.2 秒、0 调用/0 成本 | **新运行通过** |
| A7 | 分析叙述边界检查未命中禁用表述 | 达标 |

A6 已改为按 `manifest.executions` 的实际记录计算：必须存在 discover/fetch/analyze_jobs/analyze_collect/report 五段当前批次执行，最新 `analyze_collect` 必须成功且 batch 匹配最新任务书；`fetch` 区分处理数与素材数，旧格式状态明细必须与最新 `fetch` 结束时间完全相等且唯一归属。新运行 `archive-fa04742fb4` 扣除等待 24.8 秒、0 调用/0 成本，A6 通过；冻结运行保持“无法判定”。

A7 已改为检查实际进入报告的分析叙述（`why`、`virality.title_formula/audience/share_reason/emotion`），不扫描合法引文；弹幕/标题叙述不能断言剧情、反转或无依据的多数观众。

## 下一步

1. 用一次带执行记录的新运行验收 A6；冻结运行继续保留 A4/A5/A7 结果。
2. 生成 Phase 2 验收记录（A4–A7 逐项证据），见 [PHASE2-ACCEPTANCE.md](./PHASE2-ACCEPTANCE.md)。
3. v0.1 文稿能力（本地 ASR）另立阶段，不混入本次 Phase 2。
