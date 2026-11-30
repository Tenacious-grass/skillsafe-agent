# 项目长期约定

## 协作方式
- 项目采用 WorkBuddy + Codex 两个 Agent 协作推进。工作区中出现的未提交改动（文档迁移、旧文件删除、新增 README/CONTRIBUTING/docs 等）是双 Agent 协作的正常产物，应予以接纳，不要回滚、覆盖或当作异常。
- 每次任务开始前先执行 `git status`，说明自己的修改范围；结束时检查 Git 状态，避免覆盖另一个 Agent 的改动。
- 用户若声明某批改动由另一 Agent 产生，直接接纳，不再要求确认。

## 版本与流程基线
- 当前为 `v1.0` Git 标签（提交 `efa6e6c`）+ 未提交整理，详见 `docs/VERSIONING.md`。
- 开发/验证/审查流程以根目录 `CONTRIBUTING.md` 为准，当前任务清单见 `docs/方案草案/04-待修改清单-进行中.md`。
