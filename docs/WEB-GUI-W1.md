# Web GUI W1 安装与使用

> **状态：W1 已正式签收（2026-12-10，基于提交 `44713a7`）**
>
> W1-A6 已通过 11 月 27 日 `6375`、11 月 29 日 `393b`、11 月 29 日 `4395` 三份真实「AI工具」旧归档的独立复验；三份源归档共 220 个文件，复验前后哈希与修改时间一致。W2 已获准开展。

W1 是**只读工作台**：浏览历史运行、视频、文稿、证据和报告；不创建研究、不写运行目录、不接入 A8-L 复核。

## 1. 依赖

- Python ≥3.9；
- Web 可选依赖：FastAPI、uvicorn、Pydantic；
- 前端产物已放在 `bili_radar/web/static/`，正常使用不需要 Node。

```bash
python -m pip install -e '.[web]'
```

如果只使用原 CLI，不安装 `web` extra 即可，原命令保持可用。

## 2. 启动

在仓库根目录：

```bash
bili-radar web
# 或
python -m bili_radar web
```

默认监听 `127.0.0.1:8765`，自动打开带 token 的本地 URL。终端会打印类似：

```text
bili-radar Web GUI: http://127.0.0.1:8765/?token=...
```

- 仅允许本机访问；不要把 `--host` 改成公网/局域网地址；
- token 保存在 `state/web-token`；
- 可指定端口：`bili-radar web --port 8766`；
- 无浏览器环境：`--no-browser`，然后手动打开终端输出 URL；
- 测试固定 token：`--token test-token`（仅本地调试）。

## 3. 页面

| 路由                            | 内容                                    |
| ------------------------------- | --------------------------------------- |
| `#/`                            | 任务中心：历史运行、预算、A1/A4/A8 概览 |
| `#/runs/<run_id>`               | 研究详情：快照/覆盖/阶段/视频列表       |
| `#/runs/<run_id>/videos/<bvid>` | 视频详情：分析、文稿、证据、评分、结构  |
| `#/runs/<run_id>/report`        | 已有报告浏览                            |

W1 的 A8-L 显示为“W2 接入”；不会显示为 0 或未达标。

## 4. 数据边界

- `data/runs/` 只读；启动、索引、浏览都不会改写；
- `state/gui.sqlite` 是运行索引，可删除重建；
- `state/web-token` 是本地访问令牌；
- 不把音频、文稿、评论原文上传到任何外部服务。

## 5. 验证

```bash
python -m pytest tests -q
python -m compileall -q bili_radar tests tools
```

工作台归档截图仅保存在本机。

## 6. 前端开发

当前安装、构建、打包和测试入口见 [工程规范与验收](engineering-standards.md)。前端源码在 `frontend/`，日常使用安装好的 Python 包无需 Node。

开发时分别从仓库根目录启动 `bili-radar web --no-browser` 和 `pnpm dev`。使用 Vite 输出的本机地址与当前服务提供的查询参数。浏览器回归使用独立临时服务。

W1 不包含音频播放、人工复核、A8-L 计算、新建任务或 Agent 交接；这些属于 W2–W4。

## 7. W1 验收记录（已签收）

| 编号   | 结果                                                                                                                                                                  |
| ------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| W1-A1  | `bili-radar web` 启动成功；未安装 web extra 时 CLI 模块不被 Web 导入阻塞                                                                                              |
| W1-A2  | M4 API：100 返回 / 93 候选 / 10 入选，rank 1–10 保持                                                                                                                  |
| W1-A3  | AI编程：partial / limit_reached / platform_truncated，候选 18、入选 10                                                                                                |
| W1-A4  | M4 A1–A4=10/10、A8=4/10；AI编程 A2=9/10、A8=10/10                                                                                                                     |
| W1-A5  | API 浏览前后两份真实运行的文件哈希/修改时间一致；缺映射不生成 `redaction_map.json`                                                                                    |
| W1-A6  | 新格式/旧格式/混合格式统一校验；旧归档缺 accepted_bvids 时从报告卡片与验收 CSV 回查接受集合；部分收集、emit-jobs、空任务书、同秒批次、任务书增删/替换均隔离；过期 409 |
| W1-A7  | 空运行、缺产物、旧 manifest 无批次均返回降级结果                                                                                                                      |
| W1-A8  | 两运行并发/交替读取返回各自 run_id；读锁隔离脱敏上下文                                                                                                                |
| W1-A9  | 删除 `state/gui.sqlite` 后重建索引仍返回正确运行                                                                                                                      |
| W1-A10 | 401/403/404；运行目录本身及 covers/transcripts/evidence/analysis 等目录 junction、非法 BV/动态路径均拒绝；单文件符号链接受环境限制 skip；CSP/Origin 校验              |
| W1-A11 | Playwright：首页→运行→视频→文稿→报告→刷新；视频/运行/报告切换、前进后退、快速切换均无旧数据                                                                           |
| W1-A12 | 现有 + W1 测试全绿（261 passed, 1 skipped），compileall、TypeScript 检查通过                                                                                          |

工作台归档截图仅保存在本机。

## 8. 正式签收

- 签收日期：2026-12-10；
- 签收基线：`44713a7`；
- W1-A1 至 W1-A12 全部通过；全套 pytest 261 passed、1 skipped；唯一 skip 为当前 Windows 环境无法创建单文件符号链接；
- W1-A6 旧归档专项：三份缺少 `accepted_bvids` 与 `artifact-validity.json` 的真实「AI工具」归档，等量替换已接受任务书后，旧报告/验收表均 409；Markdown/CSV 单项重生成独立有效；恢复原集合后正常读取；
- 三份源归档 220 个文件哈希与 mtime 前后一致；
- W1 明确未实现：音频播放/定位、人工复核、A8-L 计算、新建任务、后台任务、Agent 交接、报告生成；这些属于 W2–W4。
- W1 已完成，正式进入 W2 阶段；W2 范围以已批准的 Web GUI 设计为准。
