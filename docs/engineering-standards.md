# 工程规范与验收

2026-12-15 在 `8e85e50` 工作区接入全栈工程规范 v1.18，使用 engineering-standards 1.0.0。范围包括仓库治理和 Vue 前端。Python CLI 仍可独立安装，FastAPI 从 Python 包的 `web/static` 提供本地工作台。历史 W1–W4 文档的开发命令和脚本文件名以本页为准。

## 首次开发

在仓库根目录用 fnm 读取 .node-version，准备 Node 24.21.0 和 pnpm 12.4.2。在独立 Python 虚拟环境中安装开发依赖。CI 使用 Python 3.12。Windows 下测试子进程需要 UTF-8 输出，`tests/conftest.py` 默认设置 `PYTHONUTF8=1`。日常运行已打包的 Web GUI 无需安装前端工具。

```sh
fnm install
fnm use
python -m pip install -e ".[web,dev]"
pnpm install --frozen-lockfile
pnpm hooks:install
pnpm exec playwright install chromium
pnpm check
```

`pnpm dev` 启动 Vite，严格使用 5173 端口，API 代理指向 127.0.0.1 的 8765 端口。另开终端运行 `bili-radar web --no-browser`。Vite 从 frontend 目录读取环境文件。当前没有业务环境变量。若新增 VITE_ 变量，仅放可公开值，补齐 .env.example、类型和运行时校验。不要提交本机环境、运行原文、音频或访问令牌。

## 任务和数据边界

| 入口                             | 行为与失败判据                                                                                                                             |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `pnpm check`                     | 依次执行格式检查、Lint、单测、生产构建与离线浏览器、非归档 pytest。任一步非零均失败。                                                      |
| `pnpm ci:format` / `pnpm format` | Oxfmt 检查或改写前端、工具、测试和工程配置。历史验收、原始数据与第三方材料独立维护。                                                       |
| `pnpm ci:lint`                   | Oxlint、ESLint Vue 与类型规则、Playwright、Vitest 和 Stylelint。ESLint 依据 Oxlint 有效配置去重，保留未处理 Promise 检查，警告也阻止通过。 |
| `pnpm build`                     | 检查根配置与测试、Vue 脚本与模板、Vite 与浏览器用例，生成 frontend/dist。                                                                  |
| `pnpm static:sync`               | 重新构建，将入口与带哈希的 JS/CSS 同步到 Python 包，清理旧版本。将源码与生成物同时提交。                                                   |
| `pnpm static:check`              | 对比已有构建和 Python 静态目录。文件缺失、不同或有旧版本则失败。                                                                           |
| `pnpm test:unit`                 | Vitest 单次执行。业务逻辑和知识工具在 Node 中运行，Dashboard 组件使用 jsdom。                                                              |
| `pnpm test:e2e`                  | 生产构建、静态一致性检查和不依赖本机运行档案的 Chromium 测试。                                                                             |
| `pnpm test:python`               | 使用 pytest 运行不带 archive 标记的测试。新增测试默认进入 CI。                                                                             |
| `pnpm test:archive`              | 构建后用本地归档副本执行 W1、W2 竞态与过期复核、W4 交接。                                                                                  |
| `pnpm test:all`                  | 包含两组浏览器回归以及全套 pytest，要求本地运行档案完整。                                                                                  |

Playwright 每个用例启动独立的临时 FastAPI 服务，绑定系统分配的本机端口。等待服务就绪并检查入口，完成后关闭浏览器和服务，检查退出码。默认使用 Playwright 所带 Chromium，可通过 CHROME_PATH 指向兼容的本机可执行文件。PYTHON 可覆盖启动服务使用的解释器。失败产物在 frontend/test-results 和 frontend/playwright-report。

- 离线流程覆盖桌面和窄屏键盘操作、空关键词反馈、运行与视频切换、合成音频分 P 定位、复核保存、任务创建及取消恢复。任务使用模拟执行器，不能作为真实网络或 ASR 验收。
- 归档流程需要本机的 M4、AI 编程和早期 AI 工具批次，以及 data/private-acceptance 中的配套材料。部分浏览器用例需要 CHROME_PATH。只在本机保留这些素材。运行切换后残留旧对象、错误保存目标、旧表单未返回 409、复核比例错误、报告或导出缺失均视为失败。
- 直接运行 `python -m pytest -q` 保留全部回归。归档分组在 tests/conftest.py，按实际输入划分。新增可移植用例应放在不依赖这些档案的模块中。

## 治理决定

| 能力       | 等级     | 项目事实                                   | 决定                       | 完成条件                                                          | 依据和待办                                                        |
| ---------- | -------- | ------------------------------------------ | -------------------------- | ----------------------------------------------------------------- | ----------------------------------------------------------------- |
| 环境与依赖 | 必选     | 根工具和一个 Vue 应用                      | 采用 pnpm workspace        | 共享锁文件，保留子包任务。Node 范围为 >=24.21.0 且 <25            | 两个清单的直接依赖分别声明，变更后验证冻结安装                    |
| 提交门禁   | 必选     | 使用 Git                                   | 采用                       | 串行修复暂存内容并重新暂存，提交消息符合 Conventional Commits     | 生成资源单独比对，保留未暂存差异                                  |
| 前端       | 条件必选 | Vue、TS 和 CSS                             | 采用                       | 应用、模板、工具和测试进入相应类型与样式检查                      | 见 frontend/tsconfig*.json 和仓库根配置                           |
| 测试       | 必选     | FastAPI 提供随包页面，部分回归需要私有档案 | 采用                       | 离线检查可独立运行，保留全部本地回归                              | 归档分组变化时重新核对输入                                        |
| 协作与 CI  | 必选     | GitHub，目标分支 main                      | 采用                       | 对 PR 全部新增提交执行 commitlint，所有必需步骤成功才通过 Quality | [工作流](../.github/workflows/ci.yml) 与 main 分支保护已启用      |
| 本地知识   | 必选     | 项目级知识与工作树隔离                     | 采用                       | 可检索、溯源和复核。普通构建和 CI 不依赖本机知识运行时            | 见 [复核记录](project-knowledge.md) 和 [Agent 入口](../AGENTS.md) |
| 其他能力   | 按需     | 单应用，本地使用                           | 暂不采用 Nx、SSR 和 Sentry | 增加应用、服务端渲染或线上观测需求时重评                          | 暂无包发布流程，未设置必选项豁免                                  |

仓库维护者负责每季度复核，以及在运行时、锁文件、检查工具、CI、归档契约和静态资源布局变更时复验。变更作者应提供命令、结果与未覆盖范围。例外须记录条款、理由、负责人、到期时间、替代措施和复验条件，提交门禁不豁免。

### 合并与平台

向 main 合并必须通过 PR。合并前同步最新 main，解决所有审查讨论，确认当前提交的 GitHub Actions 检查 `Quality` 成功。优先使用符合提交规范的 squash 标题。保护规则同样适用于管理员，禁止强推和删除 main。当前仅一名可写维护者，必需批准数为 0。增加维护者时复核独立审查要求。

2026-12-15 复核使用 engineering-standards 1.1.2。[`24b0745` 的 main 工作流](https://github.com/Liranius/bili-radar/actions/runs/49536223629) 通过，Linux 上 31 项单测、326 项离线 Python 回归和 6 项 Chromium 回归通过。随后 [PR #1 首轮检查](https://github.com/Liranius/bili-radar/actions/runs/49544265338) 验证了提交消息、依赖快照和 `Quality`，发布任务按预期跳过。配置保护后通过 GitHub API 回读规则，并用 `gh pr checks 1 --required` 确认必需检查为 `Quality`。push 的 `CI result` 只反馈主分支状态。

仓库已开启 Dependabot 漏洞告警、秘密扫描和推送保护。2026-12-15 核对依赖图时只看到 pyproject.toml 和 Actions 工作流。为 `24b0745` 补交 pnpm 快照后，依赖图与导出的 SBOM 均显示 467 个 npm 包，与当次工作区锁文件逐项核对一致。该数量随版本变化。

### 分支门禁验收

2026-12-15 以 `96b9519` 为基线，在[临时草稿 PR #2](https://github.com/Liranius/bili-radar/pull/2) 对受保护的 main 验证。全程不调整保护规则，不尝试合并测试提交。观察 GitHub 返回的 `mergeStateStatus` 与必需检查 `Quality`。

| 场景                               | 远端证据                                                                                     | 结果                                                                                     |
| ---------------------------------- | -------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| 前一条提交消息不合规，最后一条合规 | [提交检查](https://github.com/Liranius/bili-radar/actions/runs/49548882017/job/152557413625) | commitlint 拒绝前一条消息，Quality 失败，BLOCKED                                         |
| 跳过必需步骤                       | [快照检查](https://github.com/Liranius/bili-radar/actions/runs/49549066214/job/152558053074) | 汇总明确报告缺少 snapshot，Quality 失败，BLOCKED                                         |
| 故意引入失败断言                   | [单元测试](https://github.com/Liranius/bili-radar/actions/runs/49549735341/job/152560427853) | 单测和 Quality 失败，BLOCKED                                                             |
| 移除故障并恢复工作流               | [首次恢复](https://github.com/Liranius/bili-radar/actions/runs/49550056563)                  | Quality 成功，CLEAN                                                                      |
| 新提交和取消                       | [首次运行](https://github.com/Liranius/bili-radar/actions/runs/49550559151/attempts/1)       | 新提交排队时已回到 BLOCKED，旧结果未沿用。取消后 Checks 取消、Quality 失败，仍为 BLOCKED |
| 原提交重新运行                     | [第二次运行](https://github.com/Liranius/bili-radar/actions/runs/49550559151/attempts/2)     | Quality 成功，CLEAN                                                                      |

变更工作流或分支规则后，在独立测试分支复验。草稿状态始终不变，CLEAN 仅表示当次合并检查通过。

### pnpm 依赖图维护

CI 在根目录用 `pnpm sbom --lockfile-only --sbom-format cyclonedx` 生成工作区清单，再加 `--prod` 生成生产清单。[转换脚本](../scripts/pnpm-snapshot.mjs) 核对依赖引用和生产范围，生成 [GitHub 依赖快照](https://docs.github.com/en/rest/dependency-graph/dependency-submission)。PR 仅验证清单，不发布。

main 的 push 检查通过后，独立任务 `Publish pnpm dependency graph` 读取本次运行保留一天的快照。只有该任务具备写权限，不检出项目，也不运行仓库脚本。提交前核对分支、运行编号和 main 最新提交，跳过已过期的运行。更新 pnpm、锁文件或工作流后检查该任务和[依赖图](https://github.com/Liranius/bili-radar/network/dependencies)，核对包版本及数量。发布失败时修复原因并重跑最新 main 的 push 工作流。

## 本地验收记录

2026-12-15，Windows，基线 8e85e50 及本轮未提交变更。除特别注明外从仓库根目录执行。通过的命令均返回 0。依赖精确版本见两个 package.json 和根锁文件。下表列出复验时需要关注的差异。

| 能力       | 选型和配置                                                 | 验证命令或对象                                                          | 实测结果                                                                       | 遗留与复验条件                                    |
| ---------- | ---------------------------------------------------------- | ----------------------------------------------------------------------- | ------------------------------------------------------------------------------ | ------------------------------------------------- |
| 环境与依赖 | .node-version 和 packageManager，Node 24.21.0、pnpm 12.4.2 | 独立副本执行 `pnpm install --frozen-lockfile`、build 和 static:check    | 安装成功，重新构建后 3 个文件逐字节一致                                        | 更新依赖或构建工具后复验                          |
| 提交门禁   | lefthook.yml，Lefthook 2.1.14 和 commitlint 21.2.2         | 临时 Git 仓库安装 hooks 并真实提交                                      | 验证非法消息、暂存修复、部分暂存保留、不可修复错误、改名、删除和无匹配文件     | 未在项目分支制造测试提交                          |
| 前端       | Vue 3.5.47、Vite 6.4.6、TypeScript 5.9.3、vue-tsc 3.3.11   | 规范 verify.mjs 依次执行 ci:format、ci:lint、test:unit、build、test:e2e | 五项通过，9 个浏览器测试文件均进入 TS 和 ESLint 检查                           | 应用仍支持 `pnpm --dir frontend run build`        |
| 测试       | Vitest 4.1.11、Playwright 1.65.2 和 pytest                 | test:unit、test:e2e、test:archive 和隔离副本 Python 回归                | 单测 31 项，离线 Chromium 6 项，归档 Chromium 4 项通过                         | 业务结果见下文。Python 本机 3.14.5，CI 目标 3.12  |
| 协作与 CI  | .github/workflows/ci.yml                                   | 本地执行必需步骤校验逻辑，frontend 下使用 CI 参数运行浏览器             | 18 组模拟结果符合预期，失败、取消、缺失或跳过必需步骤均被拦截。浏览器 6 项通过 | 真实 PR 复验见上方分支门禁验收                    |
| 本地知识   | Basic Memory 0.24.1 和项目 .codex 配置                     | knowledge:doctor、MCP 检索与读回、knowledge:check                       | 27 个工具，启动上下文和读回通过                                                | [跨会话复核已通过](project-knowledge.md#复核记录) |

### DSH 复验

2026-12-16，Windows，DSH 0.3.0-rc.2（desktop profile），基于 `c7018d6` 的工作区。`AGENTS.md` 与项目级 `.agents/skills` 正常加载；Basic Memory MCP 通过本机 profile 级连接绑定当前检出，项目列表和检索读回通过。会话自动加载的边界见[项目知识](project-knowledge.md)。

DSH 的 `workspace-write` 沙箱会阻止 Node 管道子进程，`pnpm check` 在该模式下以 `spawn EPERM` 中止。本轮首次执行时，`tests/test_web_w3_review.py` 中两处 CLI 输出断言受 Windows 默认代码页影响；`tests/conftest.py` 为测试子进程启用 UTF-8 后，完全权限下的格式、Lint、33 项单测、生产构建、静态资源检查、6 项 Chromium 和非归档 pytest（325 通过、1 跳过、112 项归档未选中）全部通过。

2026-12-17 追加冷启动与新会话复验：在 `bili-radar` 目录用 `dsh --profile headless` 启动新进程，通过临时 overlay 加载同一 Basic Memory MCP 配置后创建新会话。会话收到 `AGENTS.md`，`project-knowledge` 技能从项目 `.agents/skills` 加载，`mcp__basic-memory__search_notes` 命中 `codex/remember/browser-regression`。

同日稍晚重启 DSH Desktop Host 后，在新 fork 会话中复验：`project-knowledge` 从项目 `.agents/skills` 加载，Basic Memory MCP 的项目列表返回 `bili-radar`，检索同样命中该笔记。fork 会话继承历史中的 `AGENTS.md` 指令；全新空白会话的首次注入以 headless 新会话复验为准。

2026-12-19 新增本机 Host 插件 `@local/basic-memory-hooks`（desktop profile 已启用，源在 `.dsh/basic-memory-hooks`，不随仓库分发）。插件按会话工作目录发现 `.codex/basic-memory.json` 与 `scripts/knowledge.mjs`，在会话开始/恢复时运行 `hook session-start` 并在首个 `agent/pre-step` 注入上下文；在 `compaction/start` 尽力运行 `hook pre-compact`，成功压缩后以 `source: compact` 注入 checkpoint 提示，并把 `codex:bm-checkpoint` 适配为 `bm-checkpoint`。headless 新会话已验证启动注入；另用降低压缩阈值的 headless 会话验证了真实自动压缩后的 checkpoint 提示注入，模型调用 `bm-checkpoint` 并在 Basic Memory 创建了 checkpoint（测试产物已删除）。降低阈值仅用于触发验证，且造成多次重复压缩；默认压缩策略不受影响。实现、事件映射、回滚和限制见 [DSH 上下文钩子](dsh-hooks.md)。

同日通过 Desktop Host 的新建会话接口创建普通空白会话（`isSeeded=false`，`agentPreset=standard`），发送首条消息后，会话在首个 `request/header` 前记录了来源为 `basic-memory` 的上下文，模型完成回复。该验证会话保留在 bili-radar 工作区；用于创建它的临时 probe bundle 已移除。

### 失败验证

2026-12-15 在 `5a59657` 复核依赖图变更。Windows 的 `pnpm check` 复跑通过，33 项单测、6 项离线 Chromium 和 325 项 Python 测试通过，1 项目录链接测试跳过，112 项归档用例未选中。首次完整执行有两项 W3 恢复测试失败，单独复跑模块 42 项通过，再对两项各复跑 10 次均通过，原因未确定。对更新后的必需步骤检查做了 22 组本地验证，涵盖成功以及快照等步骤失败、取消、跳过和缺失。

在一次性副本中，锁文件失配返回 1。Node 24.20.0 的安装、脚本和 pnpm exec 都返回 1。TS 和 Vue 中的未处理 Promise、模板缺键、非法 CSS 和独占浏览器测试分别触发 no-floating-promises、require-v-for-key、declaration-property-value-no-unknown 和 no-focused-test。模板未知属性和浏览器脚本类型错误令构建返回 2。单测和浏览器失败断言均返回 1。恢复后正常检查通过。

### 冒烟和业务回归

- 390 和 1440 像素视口下验证帮助对话框、键盘关闭和焦点返回、空关键词提示、页面宽度、运行和视频证据导航。离线分 P 音频、复核和任务恢复均通过。
- 用本地归档副本验证运行切换、迟到响应、过期复核冲突和 W4 交接。四项通过。未连接真实平台或 ASR 服务。
- 无归档的干净副本运行 `python -m pytest -q -m "not archive"`，321 项通过，1 项跳过，112 项归档用例未选中。在另一个临时副本加入本机归档后运行全套 pytest，433 项通过，1 项跳过，耗时 459 秒。Windows 当前环境不能创建符号链接，跳过 tests/test_web_w1.py 中对应检查。Starlette 提示其 TestClient 使用 httpx 已弃用，更新测试依赖时需复验。
- 全套首次运行曾出现 3 项 W3 恢复失败。独立运行这 3 项共 10 轮均通过。针对测试遗留的任务线程，在用例结束时关闭执行器并等待心跳线程退出，保留原业务断言。全套复验通过，尚未确定首次失败的唯一原因。

项目级版本与许可见 [第三方说明](../THIRD_PARTY_NOTICES.md)。

## 本地归档和公开材料

仓库不分发会话原文、真实批次与视频编号、逐字校订、选题原件及含真实运行内容的截图。公开报告中的样本编号用于跨表核对，不能用于访问原视频。本机归档与测试只在持有原始材料时使用。普通 CI 无需这些数据。

- 在 data/runs 下保留原始运行副本，在 data/private-acceptance 下保留与其配套的 fixtures.json、M4-20261205 原件和选题清单。整个 data 目录均不入库。
- fixtures.json 包含冻结的运行标识、视频标识以及标题、文稿和校订断言的期望值。Python 和 Playwright 测试读取同一份本地预期，禁止用受测接口的输出动态替代。
- 工作台的 M4 导入使用本机复核原件。docs/acceptance 中的公开摘要用于核对指标，不能导入工作台。
- 用 `python tools/check_checklist.py` 核对本机选题清单。默认 A 组为 `data/private-acceptance/ab-default`，B 组为 `data/_probe/ab_coverage`，也可用 `--a-run` 和 `--b-run` 指定对应批次。A 组使用冻结的 `analysis/regen` 原件在独立副本中重新生成报告和 JSONL。后续重跑的分析可能使用其他策略，不能替代冻结批次。
