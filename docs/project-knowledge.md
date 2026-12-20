# 项目知识

以代码、配置、README 和已批准决定为依据。项目标识为 `Liranius/bili-radar`。首次在本机安装 uv 后依次运行 `pnpm knowledge:setup` 和 `pnpm knowledge:doctor`。需要下载 Python 3.12、Basic Memory 0.24.1 及索引模型。运行时和模型默认位于 `~/.cache/bili-radar-memory`，可统一设置 `PROJECT_MEMORY_CACHE`。运行时独立于构建。MCP、hooks 和 knowledge:cli 使用当前 worktree 下的 docs/knowledge，数据库按真实路径隔离。项目技能说明检索、维护和清理方式。

用 `pnpm knowledge:check --since <提交>` 检查变化。基点须为 HEAD 或其祖先。历史改写后若无法确认上次已复核的有效祖先，运行 `pnpm knowledge:check --all` 做全库盘点并记录覆盖限制。脚本输出仅为候选。

## 使用边界

只读复核在 Git 根目录直接运行 `node scripts/knowledge-review.mjs check --since <提交>`。MCP 检索不足时用 `node scripts/knowledge-review.mjs find 关键词 --scope current --limit 5`。提议用 `pending`，历史用 `history`。缺少依赖时 pnpm 可能自动安装并写入锁文件。若 Node 报缺少 `js-yaml`，可用 `git grep -n -m 5 -F -e 关键词 -- docs/knowledge` 定位已跟踪笔记，再核对状态、替代关系、来源和未跟踪的相关文件。

Codex 从项目的 .codex/config.toml 和 .codex/hooks.json 加载 MCP、SessionStart 和 PreCompact。新会话需要信任此项目。配置变更后核对工具清单和启动上下文，再用 read_note 读取已知标识。启动器不会自动安装依赖。详见 [维护技能](../.agents/skills/project-knowledge/SKILL.md) 及 [来源和许可](../THIRD_PARTY_NOTICES.md)。仅记录可随代码审阅的结论和来源，严禁收录原始运行、音视频、用户标识和访问令牌。

DSH 0.3.0-rc.2 的 desktop profile 另行接入：项目级 skills 由 `.agents/skills` 原生发现，Basic Memory MCP 通过本机 profile 级配置连接并绑定当前检出。2026-12-16 实测 MCP 项目列表返回 `bili-radar`，检索命中 `codex/remember/browser-regression`。DSH 不读取 `.codex/config.toml` 和 `.codex/hooks.json`；DSH 侧的 SessionStart 等价上下文和压缩后 checkpoint 提示由本机 Host 插件 `@local/basic-memory-hooks` 提供（源在 `.dsh/basic-memory-hooks`，不随仓库分发），其 `pre-compact` 调用是非阻塞 best-effort，checkpoint 仍由模型在压缩后写入；实现与运维见 [DSH 上下文钩子](dsh-hooks.md)。DSH 的 MCP 连接固定绑定一个检出，不随其他仓库或 worktree 切换；该配置属于本机 profile，不随仓库分发。

2026-12-17 用 `dsh --profile headless` 的新进程和新会话复验：`AGENTS.md`、`project-knowledge` 技能和 Basic Memory MCP 检索均可加载。同日稍晚重启 DSH Desktop Host 后，fork 会话复验也通过；fork 沿用继承的 `AGENTS.md` 指令历史，空白新会话的首次注入以 headless 复验为准。

2026-12-19 用新的 headless 会话复验了 `@local/basic-memory-hooks` 的启动上下文注入；另用降低压缩阈值的测试会话复验了真实自动压缩后的 checkpoint 提示注入，模型通过 `bm-checkpoint` 在 Basic Memory 写入了 checkpoint（测试产物随后删除）。同日通过 Desktop Host 新建普通空白会话并发送首条消息，首个 `request/header` 前出现 `basic-memory` 上下文；Desktop 新会话触发已复验。

## 复核记录

按日期记录范围、起止提交、依据、结论、遗留问题及复验条件。只有语义复核完成的范围才更新基点。

2026-12-15 在基线 `8e85e50` 的工作区首次接入。已核对浏览器测试与归档隔离笔记所列来源。独立 MCP 进程已检索并读回 `codex/remember/browser-regression`，项目启动钩子的组件诊断已通过。新 Codex 会话的自动加载和长期维护效果待验证。本次变更尚未提交，未推进正式复核基点。

### 2026-12-15 跨会话复核

范围为 `c89eb45` 至 `96b9519` 的项目启动、[浏览器回归与本地归档隔离](knowledge/codex/remember/browser-regression.md)及其 6 个来源。来源无变化，MCP 读回与 Git 正文一致。本条只推进该范围的复核基点至 `96b9519`。

- 在 Windows 上分别从 Git 根目录和 `frontend` 启动无历史的 `codex exec --ephemeral --sandbox read-only` 会话。两次都收到 Basic Memory 启动上下文，识别 `bili-radar`，实际调用 `search_notes` 和 `read_note`。回答分别覆盖离线与归档测试边界、静态资源同步和隐私要求。
- 在一次性仓库中先后提交旧决策、已批准的替代决策和待批准提议。两个独立 MCP 进程读回了变化，主项目未命中样本。隔离仓库没有授予项目信任，新会话经本地回退正确区分了现行规则、失效例外与尚未获批的提议。
- 首次回退时 pnpm 在隔离仓库生成了依赖目录和锁文件。调整只读指引后，新会话在无本地安装的样本上用 Git 查到正确依据，复验工作区干净。修改启动器、项目标识、检索入口或 Codex 配置后复验。长期维护效果仍需按季度复核。
