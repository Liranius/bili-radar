# 工程模板及第三方材料

工程配置由 Liranius/vue-baseline 的 b8564ebb949a4412e67cba5e643eb52c16c452e8 派生，工程模板与知识启动器的 MIT 许可见 [vue-baseline-LICENSE](docs/licenses/vue-baseline-LICENSE)。2026-12-07 调整了依赖、目录、CI 和检查范围，替换示例业务，参考 Liranius/vue-nest-baseline 的 e5d536e914efb2abe10fd72bb307f8bae3060eaf 重新实现最小 Nx 编排。模板版本是复验组合，现有项目采用兼容版本。

项目知识启动器和检查器来自 basic-memory-setup 的 vue-baseline 素材（上游 2f7f126fff06416afec23e4d064a3d6269055ffd，MIT，同一版权声明），含 v1.18 复核扩展和项目缓存变量适配。2026-12-09 增加复核基点祖先校验、回归测试和恢复指引。运行时 Basic Memory 0.24.1 另行安装，不随应用发布。

Basic Machines / Basic Memory 1d0e09b6f4876c3f339c30e8dbfcf66e59e2c356 的 plugins/codex/skills 中 bm-orient、bm-decide、bm-writing、bm-remember、bm-checkpoint 五个官方技能来自上述 Vue 固定快照。原文位于 .agents/skills/bm-*。保留原文、元数据、图标及各目录的 LICENSE。docs/knowledge/schemas 的三个派生 schema 来自同版本 plugins/codex/schemas，修改记录见文件头。两类材料均按 AGPL-3.0-or-later 保留各自许可，与工程 MIT 许可分开。源代码见 https://github.com/basicmachines-co/basic-memory/tree/1d0e09b6f4876c3f339c30e8dbfcf66e59e2c356/plugins/codex 。

2026-12-15 为 bili-radar 的 Python 与 Vue 混合仓适配了根目录工具配置、提交钩子、GitHub Actions、scripts/knowledge*.mjs、tests/knowledge*.test.ts 和项目级配置。项目缓存使用 PROJECT_MEMORY_CACHE 或 ~/.cache/bili-radar-memory。官方技能和 schema 保留上游声明。项目自有代码许可见根目录 [LICENSE](LICENSE)。
