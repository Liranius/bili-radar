# DSH 上下文钩子

本文记录 bili-radar 在 DSH 0.3.0-rc.2 中接入 Basic Memory 项目知识的本机 Host 插件：它的目标、事件映射、运行方式、验收结果和迁移边界。插件是当前机器的试点，不属于仓库代码；项目层面的验证记录见[工程规范](engineering-standards.md#dsh-复验)，Codex 与 DSH 的配置边界见[项目知识](project-knowledge.md)。

## 目标与范围

DSH 不读取 Codex 的 `.codex/config.toml` 和 `.codex/hooks.json`，因此需要把 Basic Memory 依赖的 Codex 事件翻译成 DSH 的 Host 事件。插件提供两项可观察效果：

- **会话开始上下文**：在会话开始、恢复或清空后的首个模型请求前注入项目的 Basic Memory brief。
- **压缩后 checkpoint 提示**：在成功压缩后，以 `source: "compact"` 运行 session-start，把 checkpoint 提示注入后续模型请求。

插件不实现通用 hooks 行为，也不执行任意用户命令。它只发现并调用仓库已有的 `scripts/knowledge.mjs`，与项目自己的知识入口保持一致。

## 安装与组成

- 包名：`@local/basic-memory-hooks`
- 本机源目录：`.dsh/basic-memory-hooks`（位于本地 `.git/info/exclude` 覆盖的 `.dsh/` 中，不随仓库分发）
- 兼容范围：`engines.dsh` 为 `^0.3.0-rc.2`
- 安装位置：desktop profile 的本地 bundle；2026-12-20 检查时状态为 enabled / active
- bundle 包含 Host `index.js`、`package.json`、`cordis.patch.yml`、显示资源和 `docs/DETAIL.md`

插件只使用 Node 内置模块，不引入 npm 依赖；上下文消息按 DSH 的 user-role 消息结构构造。MCP 连接由另一个本机 bundle 负责，本插件不启动、不管理 MCP。

启用、禁用和移除通过 DSH 的 Plugins 界面或 `plugin_manager` 完成，不手工修改 profile 的 `package.json`。安装或修改后，启动注入从新建或恢复的会话开始生效；安装前已存在的会话不会补做启动注入。

## 事件映射

| Codex / Basic Memory 行为                                 | DSH 事件                                                   | 插件动作                                                                    |
| --------------------------------------------------------- | ---------------------------------------------------------- | --------------------------------------------------------------------------- |
| `SessionStart`（`startup`、`resume`、`clear`、`compact`） | `agent/created`，随后首个 `agent/pre-step`                 | 启动 `hook session-start`，在下一次模型请求中注入 brief                     |
| `PreCompact`                                              | `session/event` 的 `compaction/start`                      | 尽力启动 `hook pre-compact`；不阻塞压缩                                     |
| 压缩后的 checkpoint 提示                                  | `session/event` 的 `compaction/end`，随后 `agent/pre-step` | 若没有压缩错误，以 `source: "compact"` 运行 `hook session-start` 并注入提示 |

### 为什么压缩后注入

Basic Memory 0.24.1 的 Codex 路径在 `PreCompact` 阶段只捕获生命周期 envelope，然后直接返回，不写 checkpoint；checkpoint 提示来自压缩结束后以 `compact` 触发的 `SessionStart`，由模型调用 `bm-checkpoint` 写入。DSH 插件复现的是这条实际保存路径。

因此，本插件达到的是 **Codex 现有行为的等效**，不是“在压缩前无条件写完完整 checkpoint”的承诺。checkpoint 仍依赖模型执行，内容来自压缩后的上下文；DSH 也没有可供等待的通用 pre-compaction 扩展点，`pre-compact` 只能是非阻塞 best-effort。

## 执行细节

### 项目发现

从当前 Agent 会话的 `cwd` 向上查找，只有同时找到 `.codex/basic-memory.json` 和 `scripts/knowledge.mjs` 时才参与。没有该配置的仓库不会触发 hook。子代理会话（session origin 为 `subagent` 或 delegation depth 大于 0）跳过。

### Hook 调用

插件使用 `node <repo>/scripts/knowledge.mjs hook session-start` 或 `hook pre-compact` 启动子进程，通过标准输入传递 Codex 兼容的 JSON。子进程有 20 秒超时、输出上限和退出码检查；失败只记录日志，不打断会话。当前使用的是 `knowledge.mjs` 已经支持的 Codex 输入形状，因此 checkpoint 提示中的 `codex:bm-checkpoint` 会被替换为 DSH 可用的 `bm-checkpoint` 技能名，其他提示文本保持不变。

### 消息注入

`agent/pre-step` 以 `prepend` 方式注册：先让其他监听器完成 `next()`，再把待处理的上下文附加到即将进入的请求消息列表。注入消息的 source 为 `basic-memory`，form 为 `snapshot`，内容包在 `<system-reminder>` 中；同一批请求内会去除重复文本。如果决策被拒绝或消息列表为空，上下文保持待处理，不会单独形成一次上下文请求。

会话状态按 `SessionId` 保存，记录该会话的项目根、待处理 hook promise 和取消控制器。`agent/disposed` 和插件卸载会取消未完成的 hook，避免旧会话状态继续注入。

### 压缩事件

- `compaction/start`：启动 `pre-compact`，但不等待它完成。
- `compaction/end`：若事件带有 `error`，不注入 checkpoint 提示；否则调度一次 `session-start`（`source: "compact"`）。
- 如果压缩发生在某个 `pre-step` 的 `next()` 内部，`compaction/end` 已经同步到达，该 `pre-step` 会等待新调度的 session-start，并把提示放入同一个即将发出的模型请求。

## 安装与回滚

安装使用本地 bundle 目录（即 `.dsh/basic-memory-hooks`）。移除插件即可停止全部行为；项目仓库、会话日志和既有 Basic Memory 笔记不会被删除。临时禁用与彻底移除都在 Plugins 管理界面完成。

要重建本机试点，需要同时具备：

1. 该本地 bundle 源码；
2. desktop profile 的 Basic Memory MCP 连接（当前为 `scripts/knowledge.mjs mcp`）；
3. 项目自己的 `.codex/basic-memory.json` 和 `scripts/knowledge.mjs`。

由于 `.dsh/` 不随仓库分发，干净检出不会自带这个插件。长期方案应把插件或安装资产提炼进 Plumbline 的 `basic-memory-setup` 适配部分，并同步处理 MCP 的项目作用域。

## 验证

2026-12-19 至 2026-12-20 已完成的验证：

- **headless 新会话启动注入**：首个 `request/header` 前出现一条 `source.kind = basic-memory` 的上下文，内容为项目 session brief。
- **上下文路径集成测试**：覆盖启动注入、后续步骤不重复、`compaction/start`、`compaction/end`、checkpoint 提示注入以及 `codex:bm-checkpoint` 到 `bm-checkpoint` 的替换；测试使用本机 `.validation/fake-kb` 下的项目发现与 hook 替身。
- **真实自动压缩**：在 headless 测试会话中临时降低自动压缩阈值，触发真实 `compaction/start` 和 `compaction/end`；成功后插件注入了 checkpoint 提示，模型通过 `bm-checkpoint` 在 Basic Memory 写出了 checkpoint。该低阈值配置低于压缩后的上下文占用，导致测试会话反复再次压缩，验证后已停止该测试进程；测试生成的 checkpoint 已删除。正常默认压缩策略不触发这种循环。
- **Desktop 新会话**：通过 Desktop Host 的会话接口创建 `isSeeded=false` 的普通新会话并发送首条消息，首个 `request/header` 前记录到 `basic-memory` 上下文，模型正常回复。用于创建该会话的临时 probe bundle 已移除。

合并前在 Windows 完全权限下运行了完整 `pnpm check` 并通过；hooks 插件位于本机忽略目录。本地 `.validation/` 中的验证脚本、overlay 和日志不随仓库分发。

## 已知限制与后续

- 没有阻塞式 pre-compaction 回调；`pre-compact` 只能异步执行。
- 不向 `pre-compact` 传递 Codex 格式 transcript，生命周期捕获仅尽力而为。
- checkpoint 仍由模型在压缩后写入；模型未执行提示时不会产生 checkpoint。
- 提示与元数据沿用 Basic Memory 的 Codex harness 约定，因此 checkpoint 仍按 Codex 类型和标签记录。
- MCP 连接当前由独立的 profile 级配置绑定到本检出；与本插件的按会话项目发现并不完全对称。
- 后续工作：在 Plumbline 中提供可重现的 DSH 适配资产，并按项目固定 MCP 作用域；Plumbline 当前正在升级，迁移暂缓。如有需要，再评估确定性预压缩快照或 compaction provider 级接入。
