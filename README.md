# mio-cli

**`mio-cli` 是基于 [MIO-KITCHEN-SOURCE](https://github.com/ColdWindScholar/MIO-KITCHEN-SOURCE) 的 CLI 解压包工具。**

MIO-KITCHEN-SOURCE 是用 Python + Qt 写的图形化 ROM 工具。`mio-cli` 基于它的解包/打包引擎，做成专注解包与打包的 CLI 工具：同一套引擎、同一套产物结构，但没有 GUI，也没有破坏性操作。

- **能力同源**：干活的是引擎 `src/core` 与它依赖的外部二进制，本仓库不重写解包/打包算法
- **产物互通**：解包出的目录结构与 `config/` 内容遵循原版 GUI 的约定，两边项目可互相打开、互相打包
- **行为收敛**：只保留 `unpack` / `pack` 两条核心能力，外加 4 个旁路命令；无 GUI、无 Qt 依赖
- **自带 skill**：发行包内含 `skills/mio-cli/`，AI 代理加载后可直接按正确命令与参数操作，见 [Skill 系统](#skill-系统)

因此它**不会删除你的文件**，也不会原地改写输入镜像。

## 为什么需要它

原版 GUI 适合手动操作单个镜像，但批量处理 ROM、把解包/回包接进脚本时不好用。mio-cli 保留同样的能力，另外把这几点做成默认行为：

- **非破坏性**：输入只读，中间产物只落缓存，最终产物原子释放
- **可脚本化**：`--json` 下 stdout 只输出单个 JSON，日志全部走 stderr
- **可预演**：`--dry-run` 打印完整决策计划，不写任何文件
- **可复现**：erofs 的 UUID / 时间戳 / 挂载点从 `config/<name>_fs_options` 回灌，同一配置两次构建结果一致

## 指令一览

| 命令 | 作用 | 是否写盘 |
| --- | --- | --- |
| `unpack <input>` | 解包 ROM 包或镜像 | 写 OUTPUT 与 CACHE |
| `pack <project>` | 将解包项目重新打包 | 写 OUTPUT 与 CACHE |
| `list <project> --mode unpack\|repack` | 列出可解 / 可打包分区 | 只读 |
| `info <file>` | 查看单文件类型与内部信息 | 只读 |
| `check` | 检查运行环境与外部二进制 | 只读 |
| `cache list\|info\|path\|clean\|gc` | 缓存管理 | 仅 `clean` / `gc` 删缓存 |

通用选项：`-lang` / `--lang LANG`（`en` / `zh-CN`，默认按系统 locale）、`--json`、`--log-file FILE`、`-q` / `-v`、`--cache DIR`、`--overwrite`、`--clean-cache`。

完整参数见 [docs/commands.md](docs/commands.md)。

## 多语言

`src/lang/zh-CN.json` 是全部用户可见文案的**基准文件**，其他语言文件（当前为 `src/lang/en.json`）都是它的翻译。改文案时先改 `zh-CN.json`，再同步翻译到其他语言，并保持键集合完全一致。

不带 `-lang` 时按系统 locale 自动选择语言，识别不出回落 `en`。

## Skill 系统

发版产物里带 `skills/mio-cli/`，是一个标准 Agent Skill：`SKILL.md` 提供 frontmatter（`name` + `description`）与分流表，`references/` 放参数、工作流、分区三份参考。把它放进支持 skill 的代理（如 Trae、Claude Code）的技能目录，代理遇到「解包/回包 Android ROM、super.img、boot.img、payload」这类任务时会自动命中，并按里面的命令与参数照做，不必自己猜 `mio-cli` 怎么用。

| 位置 | 内容 | 是否随发行包分发 |
| --- | --- | --- |
| `skills/mio-cli/SKILL.md` | skill 入口：frontmatter + 「想做什么 → 读哪份参考」分流表 | 是 |
| `skills/mio-cli/references/commands.md` | 全参数、退出码、erofs 回打优先级、失效项 | 是 |
| `skills/mio-cli/references/workflows.md` | 改 boot、重建 super、转格式、排错等分步流程 | 是 |
| `skills/mio-cli/references/partitions.md` | 可识别格式、类型分发、super 布局与约束 | 是 |

源码树里对应 [docs/skill/](docs/skill/)，采用「素材 → 成品 → 组装」三层结构：`docs/skill/references/` 是取材笔记，`docs/skill/contents/` 是成品正文，`docs/skill/mio-cli/` 是组装后真正分发的目录。`scripts/build.py` 构建时把 `docs/skill/mio-cli/` 整目录复制进产物，所以改文档后要重新组装并构建。

维护这套 skill 用仓库内的 [create mio-cli-skill](.agents/skills/create%20mio-cli-skill/) 技能——它规定依据 `docs/commands.md` 与 `docs/arch/*.md` 生成或同步 skill，不要手改 `docs/skill/mio-cli/`。

## 支持的格式

| 类别 | 格式 |
| --- | --- |
| 容器 | zip / tar / gzip / ozip / kdz / dz / ofp / ops / pac / NTPI |
| 镜像 | boot / vendor_boot / dtbo / ext4 / erofs / f2fs / romfs / super / payload / logo / splash / gpt / amlogic |
| 压缩 | zst / br / xz |

> `cpb` 格式需要编译 C 扩展，发行包未包含该扩展。

## 快速开始

### 方式一：下载发行包（推荐）

从 Releases 下载 `mio-cli-<版本>-win64.zip`，解压后：

```bat
rem 检查运行环境与外部二进制
mio-cli.cmd check

rem 查看镜像信息
mio-cli.cmd info D:\rom\boot.img

rem 解包（产物默认释放到 .\<输入基名>）
mio-cli.cmd unpack D:\rom\boot.img -o D:\out\boot

rem 解包前预览计划，不写盘
mio-cli.cmd unpack D:\rom\super.img.zst -o D:\out\super --dry-run

rem 打包（boot / logo / vbmeta 需指定原始镜像目录）
mio-cli.cmd pack D:\out\boot --partitions boot --source-dir D:\rom
```

环境要求：Windows x64、Python 3.10+，并安装发行包内的依赖：

```bat
python -m pip install -r requirements.txt
```

Python 不在 PATH 时可设 `MIO_PYTHON` 指向 `python.exe`。

### 方式二：从源码树运行

需要一个已就绪的引擎目录（见下方「构建」）：

```powershell
$env:MIO_SOURCE_PATH = "$PWD\MIO-KITCHEN-SOURCE"
.\src\mio-cli.cmd --version
.\src\mio-cli.cmd check
```

## 三区模型

| 区域 | 含义 |
| --- | --- |
| **INPUT** | 输入文件，全程只读，绝不改写 |
| **CACHE** | 中间产物，默认落在输入同级 `.tmp`，可用 `--cache` 指定；可续跑、可安全清理 |
| **OUTPUT** | 最终产物，先写 `.{name}.mio-part` 再 `os.replace` 原子落盘 |

删除只有一条合法路径：缓存清理，且受「位于 cacheRoot 内 + `manifest.owner == "mio-cli"` + 索引已登记」三重护栏保护。详见 [docs/arch/safety-model.md](docs/arch/safety-model.md)。

## 退出码

| 码 | 含义 |
| --- | --- |
| `0` | 成功（含按策略跳过，如 vbmeta 默认不改） |
| `1` | 存在错误 |
| `2` | 参数或审查未通过，**未写入任何文件** |

## 与原版 GUI 的兼容性

`unpack` 的产物可直接用原版 MIO-KITCHEN GUI 打开，反之亦然。为保证这一点：

| 项 | 约定 |
| --- | --- |
| 分区目录名 | 去 A/B 槽后缀：`mi_ext_a/` → `mi_ext/` |
| 分区镜像名 | `mi_ext.img`；空 B 槽不保留 0 字节占位 |
| `config/parts_info` | `{分区名: 类型}`，super 元数据内嵌在 `super_info` 键 |
| super 元数据 | 双写 `config/super_info` 与 `parts_info["super_info"]` |
| erofs 配置 | `config/<name>_fs_config` / `_file_contexts` / `_fs_options` / `_size.txt` |

`pack` 时会校验 `config/super_info` 记录的来源镜像指纹（`_source`）与项目内源 `super.img` 是否一致，不一致即拒绝重建，避免产出「能刷入但开不了机」的 super。详见 [docs/arch/data-flow.md](docs/arch/data-flow.md)。

## 构建

构建需要引擎源码 `MIO-KITCHEN-SOURCE` 作为只读外部依赖（独立仓库，不随本仓库分发）：

```powershell
git clone https://github.com/ColdWindScholar/MIO-KITCHEN-SOURCE.git
$env:MIO_SOURCE_PATH = "$PWD\MIO-KITCHEN-SOURCE"

# 引擎目录下建虚拟环境（若已存在可跳过）
python -m venv .\MIO-KITCHEN-SOURCE\.venv
$py = ".\MIO-KITCHEN-SOURCE\.venv\Scripts\python.exe"
& $py -m pip install -r .\MIO-KITCHEN-SOURCE\requirements.txt

& $py scripts\build.py build --mode release --clean
& $py scripts\build.py build --mode dev --no-zip
& $py scripts\build.py version --bump patch
```

产物落在 `out/`，只包含 AST 依赖闭包内的引擎文件，不是整个引擎。详见 [scripts/README.md](scripts/README.md) 与 [docs/arch/build-and-release.md](docs/arch/build-and-release.md)。

### 引擎版本标识

引擎 `MIO-KITCHEN-SOURCE` 自身不带版本号，上游用 tag 标记构建点，形如 `NIGHTLY_BUILD_<n>` / `CI_BUILD_<n>` / `HUM_BUILD_<n>`。构建时把引擎的 tag 与提交一起记进产物，方便核对「这个包是用哪版引擎打的」：

| 字段 | 取值方式 | 示例 |
| --- | --- | --- |
| `engineTag` | 引擎仓库的 `git describe --tags --always` | `NIGHTLY_BUILD_86` |
| `engineCommit` | `git rev-parse --short HEAD`，工作区有改动时追加 `-dirty` | `63e2bdb3-dirty` |

两者写入产物的 `BUILD-INFO.json`，同时写进 `mio_cli/_version.py` 的 `ENGINE_TAG` / `ENGINE_COMMIT`；dev 模式的启动探针横幅会打印 `engineTag=` 与 `commit=`。

用 `--always` 而不是 `--exact-match`：引擎 HEAD 不一定正好落在 tag 上，此时会退化为「最近 tag + 短 commit」，仍可追溯。引擎不是 git 仓库或 git 不可用时填 `unknown`，不中断构建。

## 仓库结构

| 路径 | 说明 |
| --- | --- |
| `src/mio_cli/` | CLI 源码包（14 个模块） |
| `src/lang/` | 语言文件（`en.json` / `zh-CN.json`） |
| `src/mio-cli` / `src/mio-cli.cmd` | 源码树启动器（sh / cmd） |
| `scripts/` | 构建与版本管理，见 [scripts/README.md](scripts/README.md) |
| `docs/` | 指令手册 + 架构文档 + 使用 skill，见 [docs/README.md](docs/README.md) |
| `.agents/` | 开发期 AI 代理技能，见 [.agents/README.md](.agents/README.md) |
| `MIO-KITCHEN-SOURCE/` | 引擎，独立 git 仓库，只读引用（已忽略） |

## 文档

- 指令手册：[docs/commands.md](docs/commands.md)
- 架构文档入口：[docs/arch/README.md](docs/arch/README.md)
- 非破坏性边界：[docs/arch/safety-model.md](docs/arch/safety-model.md)
- 面向 AI 代理的工程约定：[AGENTS.md](AGENTS.md)

## 许可证

Copyright (C) 2026 maokatl99 (https://github.com/maokatl99)

本项目以 **AGPL-3.0-only** 发布：仅限第 3 版，不含 "or (at your option) any later version" 选项。许可证全文见 [LICENSE](LICENSE)（标准 AGPL-3.0 原文，未做修改）。

引擎 `MIO-KITCHEN-SOURCE` 同样以 AGPL-3.0 发布，本项目将其作为只读外部依赖使用（不修改、不复制回写其源码）。

AGPL 第 13 条（Remote Network Interaction）适用：若把修改版作为网络服务对外提供，须向使用者提供对应源码。

## 声明

本项目的代码、文档、构建脚本与 skill 内容在开发过程中使用了 AI 辅助完成。所有产出均由维护者审阅并对其正确性负责。
