# 架构总览

**这篇解决什么问题**：mio-cli 由哪几层、哪些模块组成，它们之间的依赖方向是什么，为什么这样分层。

## 项目定位

**mio-cli 是基于 MIO-KITCHEN-SOURCE 的 CLI 解压包工具。**

MIO-KITCHEN-SOURCE 是一个用 Python 写的 Qt 图形化 ROM 工具，支持解包/打包 `boot`、`dtbo`、`ext4`、`erofs`、`payload`、`logo` 等多种镜像。mio-cli 基于它的解包/打包引擎，做成专注解包与打包的 CLI 工具：同一套引擎、同一套产物结构，但没有 GUI，也没有原版中的破坏性操作。

「CLI 解压包工具」有三层含义：

| 含义 | 具体表现 |
| --- | --- |
| **能力同源** | 真正干活的是引擎 `src/core` 与它依赖的外部二进制，mio-cli 不重写解包/打包算法 |
| **产物互通** | 解包出的目录结构与 `config/` 内容遵循原版 GUI 的约定，两边项目可互相打开、互相打包 |
| **行为收敛** | 只保留 `unpack` / `pack` 两条核心能力，外加 4 个旁路命令；剥离 Qt/PySide6 依赖；去掉「解包后删镜像」「原地改 vbmeta」等破坏性操作 |

引擎（`MIO-KITCHEN-SOURCE`）作为**外部只读依赖**被引用——不复制进本仓库，也不修改其源码。详见 [engine-integration.md](engine-integration.md)。

因此本仓库的代码重心不在「怎么解包一个 erofs」，而在**编排引擎调用**、**守住非破坏性边界**、**保证产物与原版互通**这三件事上。

## 四层架构

```mermaid
flowchart TB
    subgraph cmdLayer["命令层"]
        main["__main__<br/>argparse 六子命令"]
    end

    subgraph orchLayer["编排层"]
        unpack["unpack<br/>解包流水线"]
        pack["pack<br/>打包流水线"]
        listing["listing<br/>list/info/check"]
    end

    subgraph domainLayer["领域层"]
        cache["cache<br/>缓存系统"]
        paths["paths<br/>三区审查"]
        report["report<br/>文本/JSON 输出"]
        project["project<br/>parts_info 模型"]
        fsops["fsops<br/>非破坏文件操作"]
    end

    subgraph infraLayer["基础设施层"]
        env["env<br/>bootstrap/引擎调用"]
        buildinfo["buildinfo<br/>版本与路径"]
        config["config<br/>运行时配置"]
    end

    subgraph external["外部只读依赖"]
        engineSrc["MIO-KITCHEN-SOURCE<br/>src/core + bin"]
    end

    cmdLayer --> orchLayer
    orchLayer --> domainLayer
    domainLayer --> infraLayer
    infraLayer --> external
```

依赖是**单向**的：命令层只负责解析参数与分发，编排层独占"阶段顺序"知识，领域层提供无 UI 的通用能力，基础设施层解决进程级前提（工作目录、路径、版本），最终所有实际文件操作都落到外部引擎。

分层的判据是**导入方向**，而不是目录结构：不存在从下层反向导入上层的代码。

## 模块职责

| 层 | 模块 | 一句话职责 |
| --- | --- | --- |
| 命令层 | [__main__.py](../../src/mio_cli/__main__.py) | 注册六个子命令，记录原始 cwd → bootstrap → stdout 契约重定向 → 分发 |
| 编排层 | [unpack.py](../../src/mio_cli/unpack.py) | 解包六阶段流水线，14 个镜像 handler + 11 种容器解包器 |
| 编排层 | [pack.py](../../src/mio_cli/pack.py) | 打包流水线，含 super 动态分区重建 |
| 编排层 | [listing.py](../../src/mio_cli/listing.py) | `list` / `info` / `check` 三个只读旁路 |
| 领域层 | [cache.py](../../src/mio_cli/cache.py) | 指纹寻址缓存、manifest 状态机、任务锁、回收护栏 |
| 领域层 | [paths.py](../../src/mio_cli/paths.py) | 三区模型、越界审查、磁盘空间预检 |
| 领域层 | [report.py](../../src/mio_cli/report.py) | 一套 API 同时产出人类日志与单对象 JSON |
| 领域层 | [project.py](../../src/mio_cli/project.py) | 解包项目的 `config/parts_info` 读写与分区类型分类 |
| 领域层 | [fsops.py](../../src/mio_cli/fsops.py) | 非破坏文件原语：转 raw/sparse/dat、原子释放 |
| 基础设施层 | [env.py](../../src/mio_cli/env.py) | bootstrap（chdir + sys.path + 预热 import）、`safe_engine_call`、`ORIGINAL_CWD` |
| 基础设施层 | [buildinfo.py](../../src/mio_cli/buildinfo.py) | 版本/模式/调试开关/引擎路径的唯一解析器 |
| 基础设施层 | [config.py](../../src/mio_cli/config.py) | `mio-cli.json` 的强类型只读视图（单例 `CONFIG`） |
| 基础设施层 | [i18n.py](../../src/mio_cli/i18n.py) | 加载 `src/lang/<语言码>.json`，`t()` 查表并按 `当前语言 → en → 键名` 兜底 |
| 基础设施层 | [language.py](../../src/mio_cli/language.py) | locale 检测与 `ROUTES` 路由表，把运行环境解析成一个受支持的语言码 |

## 模块依赖图

```mermaid
flowchart LR
    main["__main__"]

    unpack["unpack"]
    pack["pack"]
    listing["listing"]

    cache["cache"]
    paths["paths"]
    report["report"]
    project["project"]
    fsops["fsops"]

    env["env"]
    buildinfo["buildinfo"]
    config["config"]
    i18n["i18n"]
    language["language"]

    main --> unpack
    main --> pack
    main --> listing
    main --> cache
    main --> env
    main --> buildinfo
    main --> config
    main --> report
    main --> i18n
    main --> language

    unpack --> cache
    unpack --> paths
    unpack --> project
    unpack --> fsops
    unpack --> report
    unpack --> env
    unpack --> buildinfo
    unpack --> i18n

    pack --> cache
    pack --> paths
    pack --> project
    pack --> fsops
    pack --> report
    pack --> env
    pack --> buildinfo
    pack --> i18n

    listing --> project
    listing --> report
    listing --> env
    listing --> config
    listing --> i18n

    cache --> env
    cache --> config
    fsops --> env
    fsops --> i18n
    paths --> i18n
    report --> env
    report --> i18n
    env --> buildinfo
    i18n --> language
```

模块依赖图只画真实 import 关系。四条需要单独说明的边：

- **`report → env`**：`report` 只 import 常量 `REAL_STDOUT`，用于 `--json` 模式下把最终 JSON 写到真实 stdout。它不调用 `env` 的任何函数，因此不构成逻辑环。
- **`env → buildinfo`**：`env._detect_source_root()` 用**函数内延迟导入**（[env.py](../../src/mio_cli/env.py)）读取 `buildinfo.resolve_engine_path()`，避免模块初始化时的循环导入。这个环只传递常量与路径，不触发 `bootstrap()`。
- **`unpack` / `pack → buildinfo`**：仅用于读取 `buildinfo.DEBUG` 决定是否打印探针信息（[unpack.py](../../src/mio_cli/unpack.py)、[pack.py](../../src/mio_cli/pack.py)），不参与流程。
- **`i18n → language`**：只在惰性初始化时用函数内导入读取 `language.resolve()`；`language` 自身不 import 任何 mio 模块，所以这条边不构成环。

除此之外，`i18n` / `language` / `project` / `config` / `buildinfo` 都不依赖其他 mio 模块，是最底层；`paths` / `report` / `fsops` 只额外依赖 `i18n`。

## 关键设计取向

| 取向 | 体现 |
| --- | --- |
| **非破坏性优先** | 所有碰盘操作都以"新文件名 + 不删源 + 原子落盘"实现；刻意不用引擎里会删源的 `utils.simg2img` 等。见 [safety-model.md](safety-model.md) |
| **输入只读、按内容寻址** | 输入副本进 `CACHE/originals`，指纹基于 abspath+size+mtime。见 [cache-system.md](cache-system.md) |
| **编排层独占流程知识** | 只有 `unpack.py` / `pack.py` 知道"接收→审查→准备缓存→中间产物→释放→核对"的顺序 |
| **延迟导入引擎** | 所有 `import src.core.*` 都在函数体内，确保 `bootstrap()` 的 `chdir` 已生效。见 [engine-integration.md](engine-integration.md) |
| **单一职责的小模块** | 14 个模块，最大的是 `pack.py`（含 super 逻辑） |

## 代码锚点

- 六子命令注册：[__main__.py](../../src/mio_cli/__main__.py) 的 `build_parser`
- 分层边界（bootstrap）：[env.py](../../src/mio_cli/env.py) 的 `bootstrap`
- 编排入口：`run_unpack` [unpack.py](../../src/mio_cli/unpack.py)、`run_pack` [pack.py](../../src/mio_cli/pack.py)

## 约束与坑

1. **不能在编排层直接 `import src.core.*` 到模块顶层**——会绕过 `bootstrap()` 的 `chdir`，导致 Windows 下 `utils.tool_bin` 算错。
2. **`report` 不能反向依赖任何上层模块**，它只允许依赖 `env.REAL_STDOUT`。
3. **`paths` / `project` / `i18n` / `language` 必须保持零 mio 依赖**，否则会引入环。

## 已知限制

- `config.py` 的 `selinux_patch` 字段（[config.py](../../src/mio_cli/config.py)）当前无调用点，属预留。
- `buildinfo.bin_subdir()`（[buildinfo.py](../../src/mio_cli/buildinfo.py)）无调用点。

## 延伸阅读

- 下一步读 [data-flow.md](data-flow.md)，看这些模块在一次真实解包中如何协作
- 三区隔离与安全边界见 [safety-model.md](safety-model.md)
