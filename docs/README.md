# `docs/` —— 文档目录

本项目全部文档。分三块，职责互不重叠：

| 子目录/文件 | 读者 | 内容性质 |
| --- | --- | --- |
| [commands.md](commands.md) | 使用者 | 指令手册：子命令、全参数、退出码、典型工作流 |
| [arch/](arch/) | 维护者 | 设计意图与不变量：为什么这样设计、哪些约束不能碰 |
| [skill/](skill/) | AI 代理 | 可直接分发的使用型 skill，随发行包一起发布 |

## 阅读入口

- **只想用工具** → [commands.md](commands.md)
- **想改代码** → [arch/README.md](arch/README.md)
- **要让 AI 代理照做** → [skill/mio-cli/SKILL.md](skill/mio-cli/SKILL.md)

## `commands.md`

单文件指令手册。组织方式：总览 → 全局选项 → 每个子命令 → 退出码 → 典型工作流 → 环境要求。

它是**唯一**记录对外行为的地方：新增 CLI 参数时必须同步更新此处（见 [AGENTS.md](../AGENTS.md) 的检查清单）。

## `arch/`

架构文档，讲「为什么」而非 API。7 篇专题（另有索引 `README.md`），共约 1,040 行：

| 文件 | 解决什么问题 |
| --- | --- |
| [arch/README.md](arch/README.md) | 索引：推荐阅读顺序与文档地图 |
| [arch/overview.md](arch/overview.md) | 四层架构、各模块职责、依赖方向 |
| [arch/data-flow.md](arch/data-flow.md) | 一次 `unpack` / `pack` 经过哪些阶段、写哪些目录 |
| [arch/safety-model.md](arch/safety-model.md) | 「非破坏性」如何被强制保证：三区隔离与删除的唯一合法路径 |
| [arch/cache-system.md](arch/cache-system.md) | 缓存如何寻址、如何续跑、如何被安全回收 |
| [arch/engine-integration.md](arch/engine-integration.md) | 引擎是只读外部依赖，`bootstrap()` 顺序的铁律 |
| [arch/build-and-release.md](arch/build-and-release.md) | 如何构建 release/dev 产物，版本号从哪里来 |
| [arch/extending.md](arch/extending.md) | 新增镜像类型 / 容器格式 / 打包器要改哪几处 |

文档里函数签名只写到「哪个模块的哪个入口」为止，不复制源码——签名看代码，这里只留设计意图与不变量。

## `skill/`

面向 AI 代理的使用型 skill，`scripts/build.py` 会把它复制进发行包的 `skills/` 目录。

它采用**三层结构**，从素材到成品单向流动：

```mermaid
flowchart LR
    src["docs/commands.md<br/>docs/arch/*.md"] --> ref["skill/references/<br/>素材区（取材用）"]
    ref --> cont["skill/contents/<br/>成品正文"]
    cont --> out["skill/mio-cli/<br/>最终产物（被分发）"]
    idx["skill/SKILL.md<br/>索引与分流表"] --> out
```

| 路径 | 角色 | 是否交付 |
| --- | --- | --- |
| [skill/references/](skill/references/) | 素材区，从上游文档摘录，保留推导过程 | 否 |
| [skill/contents/](skill/contents/) | 成品正文，只留使用者需要的行为结论 | 否 |
| [skill/SKILL.md](skill/SKILL.md) | skill 索引：frontmatter + 分流表 | 否 |
| [skill/mio-cli/](skill/mio-cli/) | 组装完成的最终 skill 目录 | **是**，随构建进入产物 |

`contents/` 与 `mio-cli/references/` 的对应文件内容保持等价，`skill/SKILL.md` 与 `skill/mio-cli/SKILL.md` 同理——组装动作是纯复制，同步由手工执行（CI 会校验两者一致）。

> **中间态文件的相对链接在 GitHub 上会失效**，这是预期行为：
> - `contents/*.md` 里的 `../../../commands.md` 是按**目标位置** `mio-cli/references/` 写的，只有复制过去后才正确
> - `skill/SKILL.md` 指向的 `references/` 是 `mio-cli/references/`，同样是复制后才成立
>
> 阅读成品请直接看 [skill/mio-cli/SKILL.md](skill/mio-cli/SKILL.md)，那里的链接全部有效。

素材区 `skill/references/` 存放从 `docs/commands.md` 与 `docs/arch/*.md` 摘录的取材笔记，不随发行包分发。

生成或更新 skill 请用 `.agents/skills/create mio-cli-skill/`，不要手改 `skill/mio-cli/`。

## 维护约定

- 改了对外行为 → 同步 `commands.md`；改了设计约束 → 同步 `arch/`
- 改了 `commands.md` 或 `arch/*.md` → 用 `create mio-cli-skill` 同步 `skill/`
- 图示一律用 Mermaid，不用 ASCII 字符画
- 过程记录（设计评审、审计结论）不入库，本目录只放长期文档
