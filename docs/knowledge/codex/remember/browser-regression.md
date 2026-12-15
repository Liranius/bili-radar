---
title: 浏览器回归与本地归档隔离
type: note
permalink: codex/remember/browser-regression
sources:
  - frontend/playwright.config.ts
  - frontend/e2e/fixtures.ts
  - tests/browser_server.py
  - tests/conftest.py
  - package.json
  - scripts/static.mjs
---

# 浏览器回归与本地归档隔离

日常开发在仓库根目录运行 `pnpm test:e2e`。该命令构建 Vue，核对 Python 包随附的静态资源，再用临时 FastAPI 服务测试。每个用例使用各自的临时 runs、state 和 gui 目录，任务走离线模拟。

`pnpm test:archive` 使用本机已有运行的副本。原始音频、文稿、运行目录、复核数据及浏览器失败截图均保留在本机。涉及归档的 pytest 用例带有 archive 标记。离线 CI 不能替代真实归档回归。

前端改动导致静态文件不匹配时执行 `pnpm static:sync` 并一起审查产物。业务验收依据见各阶段验收记录。
