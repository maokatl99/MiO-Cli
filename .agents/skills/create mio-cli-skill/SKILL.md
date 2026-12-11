---
name: create-mio-cli-skill
description: 依据 docs/commands.md 与 docs/arch 生成或更新 mio-cli 的使用 skill（SKILL.md + references/）。当需要为 mio-cli 产出面向使用者的 skill，或命令手册/架构文档变更后需要同步 skill 时使用。
---

# 生成 mio-cli 使用 skill

把 `docs/commands.md` 与 `docs/arch/` 的事实，压缩成智能体能直接照做的使用型 skill。

## 适用与不适用

适用：

- 首次生成 `docs/skill/` 下的使用 skill。
- `docs/commands.md` 或 `docs/arch/*.md` 变更后，同步更新该 skill。

不适用：

- 修改 mio-cli 源码、写架构文档、写需求文档。
- 生成与 mio-cli 无关的通用 skill。

## 第 0 步：先问要重新整理哪些内容

动手前必须先用 `AskUserQuestion` 问一次，`multiSelect: true`，四个选项一一对应：

| 选项 | 含义 | 落地文件 |
| --- | --- | --- |
| A 分区参考 | 输入格式、类型分发、分区与打包器、super 布局 | `contents/partitions.md` |
| B 工作流 | 按"前提 → 命令 → 产物 → 校验"组织的操作步骤 | `contents/workflows.md` |
| C 指令参考 | 子命令、全参数、退出码、配置、失效项 | `contents/commands.md` |
| D skill 索引 | 定位、硬约束、速查表、分流表、常见坑 | `SKILL.md` |

规则：

- 用户选中哪几项，就**只重写哪几项**，其余保持原样。
- 用户全不选（回答"无"）时，不改任何内容，直接结束。
- 用户选了 A/B/C/D 之外的自由输入，按原文理解，不硬套到四个选项。

## 目录分工

`docs/skill/` 下分三层，职责固定，不要混用：

| 路径 | 角色 | 说明 |
| --- | --- | --- |
| `docs/skill/references/` | **素材区** | 存放从 `docs/commands.md` 与 `docs/arch/*.md` 摘录的参考资料（分区参考、工作流推荐等），作为写成品时的取材来源。不是交付物。 |
| `docs/skill/contents/` | **成品内容区** | 存放将要复制进 skill 的指令 / 分区 / 工作流三份参考正文。 |
| `docs/skill/SKILL.md` | **skill 索引** | skill 入口文件，含 frontmatter 与分流表。 |
| `docs/skill/mio-cli/` | **最终产物** | 由上面三者复制组装而成，是真正被使用的 skill 目录。 |

## 第 1 步：在素材区取材

- 读 `docs/commands.md` 与 `docs/arch/*.md`，按需把相关结论摘进 `docs/skill/references/`（如 `partitions-reference.md`、`workflows-reference.md`）。
- 素材区允许保留原文措辞与更细的推导过程；成品区只留使用者需要的行为结论。
- 素材区文件不是交付物，命名自由，但要在文件开头写清来源章节。

## 第 2 步：写成品内容

只写用户在第 0 步选中的项：

- `contents/commands.md`：全局选项、`unpack` / `pack` 全参数、super 参数、`list` / `info` / `check` / `cache`、退出码、环境变量、配置字段、失效项。
- `contents/workflows.md`：每条工作流统一"前提 → 命令 → 预期产物 → 校验"，末尾附失败排查。
- `contents/partitions.md`：可识别格式、类型分发优先级、分区与打包器对应、super 布局与约束、槽位命名；开头声明清单非穷举，以 `mio-cli list` / `info` 现查为准。
- `SKILL.md`：保持短，只放"是什么 / 三条硬约束 / 速查表 / 该读哪个 reference / 最容易踩的坑 / 相关文档"。

生成规则：

1. **事实可追溯**：每个参数、枚举值、退出码都必须能在 `docs/commands.md` 找到同名同义的原文；找不到就删。
2. **失效项必须显式标注**，至少覆盖：`unpack --list` 是占位参数、`unpack --all` 不改变行为、`pack --jobs` 无效、`--keep-cache` 只是显式声明默认值。
3. **不读 `src/` 推断文档里没有的分区或参数**。
4. 术语与文档一致：`mio-cli`、`new.dat.br`、`--super-sparse`、`config/parts_info`、`config/super_info` 保持原样。
5. 每个成品文件开头写"本文覆盖什么 / 什么时候读它"，结尾写"相关文档"，用相对链接指回 `docs/commands.md` 与 `docs/arch/*.md`。
6. `SKILL.md` 的 frontmatter 必须有 `name` 与 `description`，`description` 同时说明"做什么"和"什么时候用"。

## 第 3 步：最后复制组装

内容写完后，统一复制到最终产物目录，形成完整 skill：

```text
docs/skill/mio-cli/
├── SKILL.md                    ← 复制自 docs/skill/SKILL.md
└── references/
    ├── commands.md             ← 复制自 docs/skill/contents/commands.md
    ├── workflows.md            ← 复制自 docs/skill/contents/workflows.md
    └── partitions.md           ← 复制自 docs/skill/contents/partitions.md
```

规则：

- 复制方向**单向**：`contents/` 与根 `SKILL.md` → `mio-cli/`。不要反向覆盖成品内容区。
- 只复制用户在第 0 步选中的项；未选中的文件在 `mio-cli/` 中保持原样，不要删除。
- **相对链接按最终位置书写**：`contents/*.md` 里的链接要按"最终落在 `mio-cli/references/`"来算，即指回文档用 `../../../commands.md`、`../../../arch/xxx.md`。因为复制是原样搬运，这样搬到 `mio-cli/references/` 后链接才正确；代价是直接在 `contents/` 里浏览时这些链接不可用，属预期行为，不要为了"在 contents 里也能点开"而改成 `../../`，否则复制后会全部断链。
- `docs/skill/SKILL.md` 复制为 `mio-cli/SKILL.md` 后，指向 `references/*.md` 的相对链接保持不变即可（两者层级一致）。

## 校验清单（复制后必做）

- [ ] 用户选中的项，对应文件已更新，且 `mio-cli/` 中同名文件与 `contents/` 内容一致。
- [ ] 两份 `SKILL.md`（`docs/skill/SKILL.md` 与 `docs/skill/mio-cli/SKILL.md`）的 frontmatter 都含 `name` 与 `description`。
- [ ] 成品中出现的每个 `--xxx` 参数，都能在 `docs/commands.md` 找到同名参数。
- [ ] 失效项三条（`--all` / `unpack --list` / `pack --jobs`）已写明，措辞不与 `docs/commands.md` 矛盾。
- [ ] 所有相对链接指向真实存在的文件。
- [ ] `partitions.md` 开头有"清单非穷举，以 `mio-cli list` / `info` 为准"的提示。

## 更新流程

- 文档变更时，先定位受影响的小节，只重算并改写该节，保留其余内容。
- 复用同一套目录，不新建第二份并行目录。
- 更新后重新跑一遍上面的校验清单。
