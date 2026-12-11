# `.agents/` —— 开发期 AI 代理技能库

存放**给 AI 编码代理使用的技能（Agent Skill）**，按需加载，与仓库根部的 [AGENTS.md](../AGENTS.md) 分工不同：

| 文件/目录 | 作用 | 加载方式 |
| --- | --- | --- |
| [AGENTS.md](../AGENTS.md) | 工程约定与硬约束（分层、延迟导入、非破坏性边界） | 每次会话自动注入 |
| `.agents/skills/` | 特定任务的**操作流程**（如怎么从文档生成使用 skill） | 命中描述时才加载 |

一句话：`AGENTS.md` 说「什么不能做」，`.agents/skills/` 说「某件事该按什么步骤做」。

## 目录内容

本仓库只包含 `create mio-cli-skill` 一个技能。

| 技能目录 | 解决什么问题 |
| --- | --- |
| [create mio-cli-skill/](skills/create%20mio-cli-skill/) | 依据 `docs/commands.md` 与 `docs/arch/` 生成或更新 `docs/skill/` 下的使用 skill |

只公开白名单内的技能，其余目录由 `.gitignore` 排除：

```gitignore
.agents/skills/*
!.agents/skills/create mio-cli-skill/
```

### 公开技能与文档的关系

```mermaid
flowchart LR
    src["docs/commands.md<br/>docs/arch/*.md"] --> skill["create mio-cli-skill"]
    skill --> out["docs/skill/mio-cli/<br/>可分发 skill"]
```

`create mio-cli-skill` 是本仓库专用技能：`docs/commands.md` 或 `docs/arch/*.md` 变更后用它同步 `docs/skill/`。

## 技能文件格式

每个技能是「目录 + `SKILL.md`」，`SKILL.md` 顶部必须是 YAML frontmatter：

```markdown
---
name: 技能标识（目录名，可用中文）
description: 一句话说明「什么时候用这个技能」，这是被自动加载的唯一依据
---
```

`description` 决定技能会不会被触发，所以要写清**适用场景**和**不适用场景**，而不是罗列功能。

## 新增技能

1. 在 `skills/` 下新建目录，目录名即技能标识
2. 写 `SKILL.md`：frontmatter 的 `name` + `description` 必填
3. 素材（模板、参考、示例）放技能目录下的子目录，如 `references/`、`assets/`
4. 需要随技能分发的脚本放 `scripts/`，并在 `SKILL.md` 里写明调用方式
5. 若该技能要公开，在 [.gitignore](../.gitignore) 加一条白名单 `!.agents/skills/<目录名>/`
6. 更新本 README 的「目录内容」表

## 许可

`create mio-cli-skill/` 为本仓库自有内容，随仓库以 AGPL-3.0-only 发布（见 [../LICENSE](../LICENSE)）。

## 注意

- 本目录**不是** mio-cli 的运行时依赖，删掉不影响 `mio-cli` 的功能
- 面向**使用者**的 mio-cli skill 在 [../docs/skill/](../docs/skill/)，两者不要混淆
