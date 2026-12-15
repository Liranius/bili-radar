# 项目知识

以代码、配置、README 和已批准决定为依据。项目标识为 `Liranius/bili-radar`。首次在本机安装 uv 后依次运行 `pnpm knowledge:setup` 和 `pnpm knowledge:doctor`。需要下载 Python 3.12、Basic Memory 0.24.1 及索引模型。运行时和模型默认位于 `~/.cache/bili-radar-memory`，可统一设置 `PROJECT_MEMORY_CACHE`。运行时独立于构建。MCP、hooks 和 knowledge:cli 使用当前 worktree 下的 docs/knowledge，数据库按真实路径隔离。项目技能说明检索、维护和清理方式。

用 `pnpm knowledge:check --since <提交>` 检查变化。基点须为 HEAD 或其祖先。历史改写后若无法确认上次已复核的有效祖先，运行 `pnpm knowledge:check --all` 做全库盘点并记录覆盖限制。用 pnpm knowledge:find 关键词 --scope current 查现行候选，历史追溯使用 history。脚本输出仅为候选。

## 使用边界

Codex 从项目的 .codex/config.toml 和 .codex/hooks.json 加载 MCP、SessionStart 和 PreCompact。新会话需要信任此项目。配置变更后核对工具清单和启动上下文，再用 read_note 读取已知标识。启动器不会自动安装依赖。详见 [维护技能](../.agents/skills/project-knowledge/SKILL.md) 及 [来源和许可](../THIRD_PARTY_NOTICES.md)。仅记录可随代码审阅的结论和来源，严禁收录原始运行、音视频、用户标识和访问令牌。

## 复核记录

按日期记录范围、起止提交、依据、结论、遗留问题及复验条件。只有语义复核完成的范围才更新基点。

2026-12-15 在基线 `8e85e50` 的工作区首次接入。已核对浏览器测试与归档隔离笔记所列来源。独立 MCP 进程已检索并读回 `codex/remember/browser-regression`，项目启动钩子的组件诊断已通过。新 Codex 会话的自动加载和长期维护效果待验证。本次变更尚未提交，未推进正式复核基点。
