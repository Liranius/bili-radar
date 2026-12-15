# 开发约定

在 Git 根目录使用 .node-version 指定的 Node 和 packageManager 指定的 pnpm。先查看现有差异。运行 pnpm check 做格式检查、Lint、类型检查、构建、单元测试、离线 Chromium 和 Python 回归。改动前端后先运行 pnpm static:sync，再核对 Python 包产物。真实归档复验见 docs/engineering-standards.md。提交遵循 Conventional Commits。未运行的检查说明原因。

知识检索、规则变更、复核与清理见 .agents/skills/project-knowledge/SKILL.md。只读任务不写笔记，开发前记录 HEAD，收尾核查来源变化。

不要将 data、state、运行原文、令牌和浏览器失败截图写入项目知识或提交仓库。保留 Python CLI 独立运行能力。工程规范采用记录见 docs/engineering-standards.md。
