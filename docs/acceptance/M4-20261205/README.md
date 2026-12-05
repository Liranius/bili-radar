# M4 人工复核归档（公开摘要）

- 冻结运行：`archive-673a087e61`
- 归档日期：2026-12-06
- 最终签收记录：`../../M4-ACCEPTANCE.md`

## 文件

| 文件 | 说明 | SHA-256 |
|---|---|---|
| `M4-P1-review.json` | 第 2、5、6 名语言分类及第 8 名文稿质量听辨 | `47cfea45f35ffa62077b10d32d4f8759d2818a2e631d866b2c7a6b88f7ca5e06` |
| `M4-A8-L-recalculation.json` | 基于人工复核的 A8/A8-L 正式复算 | `a62ec3a4e3597120c22d8533972b72a6793ac31355160c09f17c0b8cc2d8ec0b` |
| `final-classification.csv` | 最终分类、A8、A8-L 分母/分子 | 见文件 |

## 追溯校验

- 复核 JSON 的 `source_review_sha256` 与 `M4-P1-review.json` 实际哈希一致。
- 复核记录中的 4 个音频 SHA-256 与冻结运行 `audio/` 文件逐一一致。
- 第 8 名 `transcript_sha256` 与 `transcripts/BV186FB6A544.json` 一致。
- 原始音频、ASR 文稿、证据及正式分析保留在运行目录，不纳入版本库。

## 最终结果

- A8：4/10 = 40%，未达到原有 70% 目标；
- A8-L：4/5 = 80%，达到正式批准门槛（≥70%，N≥5）；
- 分类：L=4、M=1、N=5、U=0；
- M4 全站排行榜真实验收：2026-12-06 正式签收。
