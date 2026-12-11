# 构建与发布

**这篇解决什么问题**：如何从源码构建出 release/dev 产物？版本号从哪里来？为什么产物能脱离引擎源码独立运行？

## 构建配置是唯一来源

[scripts/build-config.json](../../scripts/build-config.json) 同时承担两件事：

1. **构建配置**：引擎路径、输出目录、依赖清单、二进制清单。
2. **版本号唯一来源**：`product.version`。

所有构建参数都从这里读，脚本内没有第二处硬编码。`mio_cli/__init__.py` 的 `__version__` 也来自 `buildinfo`（间接读本配置），不存在第二处版本号。

```json
{
  "product": { "name": "mio-cli", "version": "<ver>", "target": "win64" },
  "engine": { "sourcePath": "../MIO-KITCHEN-SOURCE", "sourceEnvVar": "MIO_SOURCE_PATH", "binSubdir": "bin/Windows/AMD64" },
  "build": { "outputDir": "out", "makeZip": true },
  "environment": { "pythonMinVersion": "3.10", "requirements": [...], "binaries": [...] }
}
```

## 双子命令

```bash
# 构建
python scripts/build.py build --mode release|dev [--out DIR] [--no-zip] [--source DIR] [--clean]

# 版本管理
python scripts/build.py version [--set X.Y.Z | --bump major|minor|patch] [--json]
```

`version` 子命令无参数时打印当前版本；`--set` 校验语义化格式后写回配置；`--bump` 自增后写回。

## build 流程

```mermaid
flowchart TD
    a["build.py build"]
    b["读取 build-config.json"]
    c["解析引擎路径<br/>--source > 环境变量 > sourcePath"]
    v{"前置校验"}
    v1["引擎目录存在"]
    v2["src/core/utils.py 存在"]
    v3["binSubdir 存在"]
    d["清理目标目录（--clean）"]
    e["复制 CLI 源码<br/>mio_cli/"]
    f["生成 mio_cli/_version.py"]
    g["AST 依赖闭包<br/>BFS 收集 src.* 子集"]
    h["复制引擎闭包文件"]
    i["复制外部二进制<br/>bin/<subdir>/"]
    j["写入启动器 / mio-cli.json<br/>requirements.txt / README.md"]
    k["写入 BUILD-INFO.json"]
    z{"makeZip?"}
    z1["打包 zip"]
    end1["输出到 out/<name>-<ver>[-dev]-<target>/"]

    a --> b --> c --> v
    v --> v1 --> v2 --> v3 --> d
    d --> e --> f --> g --> h --> i --> j --> k --> z
    z -->|是| z1 --> end1
    z -->|否| end1
```

前置校验失败会直接退出，不产生半成品目录。实现见 [build.py](../../scripts/build.py) 的 `do_build`。

## release 与 dev 的差异

```mermaid
flowchart LR
    a["build.py build"]
    m{"--mode"}
    r["release<br/>DEBUG=False<br/>产物名 mio-cli-&lt;ver&gt;-win64"]
    d["dev<br/>DEBUG=True<br/>产物名 mio-cli-&lt;ver&gt;-dev-win64"]
    shared["产物结构完全一致<br/>mio_cli/ + src/ + bin/<br/>启动器 + 配置 + 元数据"]

    a --> m
    m -->|release| r --> shared
    m -->|dev| d --> shared
```

两种模式的产物结构完全相同（同样自包含引擎闭包与二进制），差别只在 `DEBUG` 开关带来的行为：

| 维度 | release | dev |
| --- | --- | --- |
| `_version.py` 的 `DEBUG` | `False` | `True` |
| 产物目录名 | `<name>-<ver>-<target>` | `<name>-<ver>-dev-<target>` |
| `--version` 输出 | `mio-cli <ver> (release)` | `mio-cli <ver> (dev)` |
| 启动探针横幅 | 不打印 | 打印版本/模式/引擎路径/commit |
| 未预期异常 | 只输出一行错误 | 额外打印完整 traceback |

这满足"release 和 dev 用同一套脚本编译，仅参数产生不同版本"的要求。

## AST 依赖闭包

产物只包含 `mio_cli` 真正用到的引擎文件，而不是整个 `src/`。做法是从 `mio_cli/*.py` 出发做 AST 扫描 + BFS：

```mermaid
flowchart LR
    a["mio_cli/*.py"]
    b["ast.parse"]
    c["收集 src.* 导入<br/>含相对导入"]
    d["队列 BFS"]
    e["resolve_module<br/>模块名 → 文件"]
    f["补 __init__.py"]
    g["引擎文件闭包"]

    a --> b --> c --> d --> e --> f --> g
```

关键点是**相对导入解析**：`from .rangelib import RangeSet` 这类写法要用 `node.level` 回退到正确的包层级再拼接模块名。不处理的话会漏掉 `src/core/rangelib.py`，产物运行时报 `ModuleNotFoundError`。实现见 [build.py](../../scripts/build.py) 的 `scan_src_imports` / `collect_engine_files`。

## 产物布局

```text
out/mio-cli-<ver>-win64/
    mio-cli.cmd          启动器（找 Python、设 PYTHONPATH、转调 python -m mio_cli）
    mio-cli.json         运行期配置
    requirements.txt     运行依赖
    README.md            使用说明
    BUILD-INFO.json      构建元数据（模式/debug/引擎路径/tag/commit）
    lang/                语言文件（en.json / zh-CN.json）
    skills/mio-cli/      智能体使用 skill（SKILL.md + references/）
    mio_cli/             CLI 源码 + 生成的 _version.py
    src/                 引擎依赖闭包（精确子集）
    bin/Windows/AMD64/   外部二进制
```

产物是**自包含**的：引擎源码闭包与二进制都在包内，`env._detect_source_root()` 检测到 `<dist>/src/core/utils.py` 存在就直接返回产物根，不需要外部引擎。

`skills/mio-cli/` 来自仓库的 `docs/skill/mio-cli/`，由 `_copy_skill` 在构建时整目录复制。源目录缺失时只打印警告、跳过复制，不中断构建。

`lang/` 来自仓库的 `src/lang/`，由 `_copy_lang` 整目录复制，同样缺失时只警告不中断。主程序通过 `i18n.LANG_DIR`（`Path(__file__).parents[1] / "lang"`）定位它，源码树与产物布局共用这一条规则。

## 版本号流转

```mermaid
flowchart LR
    a["build-config.json<br/>product.version"]
    b["buildinfo.VERSION<br/>源码树运行时读取"]
    c["mio_cli/_version.py<br/>构建期生成"]
    d["产物运行期<br/>buildinfo 优先读 _version"]

    a --> b
    a -->|build.py 写入| c
    c --> d
```

- 源码树运行时：`buildinfo` 读 `build-config.json`。
- 产物运行时：`buildinfo` 优先读生成的 `_version.py`（脱离配置也能拿到版本）。
- `build-config.json` 始终是唯一源头，`_version.py` 只是其构建期派生物。

## 引擎版本标识

引擎 `MIO-KITCHEN-SOURCE` 自身不带版本号，上游用 tag 标记构建点，形如 `NIGHTLY_BUILD_<n>` / `CI_BUILD_<n>` / `HUM_BUILD_<n>`。构建时按两级记录：

| 字段 | 来源 | 作用 |
| --- | --- | --- |
| `engineTag` | `git describe --tags --always` | 人类可读的版本标识，如 `NIGHTLY_BUILD_86` |
| `engineCommit` | `git rev-parse --short HEAD`，工作区脏时加 `-dirty` | 精确定位到提交 |

两者同时写入 `BUILD-INFO.json` 与 `_version.py` 的 `ENGINE_TAG` / `ENGINE_COMMIT`；dev 模式的探针横幅会打印 `engineTag=` 与 `commit=`。

用 `describe --always` 而非 `describe --exact-match`：引擎 HEAD 不一定恰好落在 tag 上，此时会退化为「最近 tag + 短 commit」，仍可追溯。引擎非 git 仓库或 git 不可用时填 `unknown`，不中断构建。

## 代码锚点

- 构建配置：[build-config.json](../../scripts/build-config.json)
- 构建入口：[build.py](../../scripts/build.py) 的 `do_build`
- 版本管理：[build.py](../../scripts/build.py) 的 `do_version`
- AST 闭包：[build.py](../../scripts/build.py) 的 `scan_src_imports` / `collect_engine_files`
- 版本解析：[buildinfo.py](../../src/mio_cli/buildinfo.py) 的 `VERSION` / `ENGINE_TAG`

## 约束与坑

1. **版本号只能改 `build-config.json`**（或用 `build.py version`），不要手工改 `_version.py`——它是生成物。
2. **相对导入必须被 AST 扫描正确解析**，否则引擎闭包不完整。
3. **构建前必须校验 `binSubdir` 存在**，否则产物缺少二进制。
4. **`out/` 已被 `.gitignore` 忽略**，构建产物不入库。

## 已知限制

- `build.py` 只在 Windows 上运行（`do_build` 开头判断 `os.name != "nt"` 直接退出），当前发布目标仅 Windows x64。
- 引擎 git 信息采集失败时填 `unknown`，不报错（引擎非 git 仓库时仍可构建）。
- `env.ensure_binaries` 的检查清单与 `build-config.json` 的 `binaries` 清单口径不一致（14 vs 19 项），详见 [engine-integration.md](engine-integration.md) 的已知限制。

## 延伸阅读

- 引擎如何被引用、bootstrap 顺序：[engine-integration.md](engine-integration.md)
- 改完代码要新增接入点时：[extending.md](extending.md)
