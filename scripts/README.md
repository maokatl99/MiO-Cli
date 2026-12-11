# `scripts/` —— 构建与版本管理

本目录只有两个文件，构成 mio-cli 的**唯一构建入口**：

| 文件 | 作用 |
| --- | --- |
| [build.py](build.py) | 构建脚本 + 版本管理 CLI（标准库实现，无第三方依赖） |
| [build-config.json](build-config.json) | 版本号、引擎路径、二进制清单的**唯一来源** |

## 职责

源码树（`src/`）可以直接运行，不需要构建。本目录负责**产出一个能脱离仓库独立运行的发行包**——把 CLI 源码、引擎依赖闭包、外部二进制、skill、许可证打包到一起。

## 两条子命令

```powershell
$env:MIO_SOURCE_PATH = "$PWD\MIO-KITCHEN-SOURCE"
$py = ".\MIO-KITCHEN-SOURCE\.venv\Scripts\python.exe"

& $py scripts\build.py build --mode release --clean   # 构建 release
& $py scripts\build.py build --mode dev --no-zip      # 构建 dev
& $py scripts\build.py version                        # 打印当前版本
& $py scripts\build.py version --bump patch           # 自增并写回配置
& $py scripts\build.py version --set X.Y.Z-pre        # 指定版本（支持 SemVer 预发布后缀）
```

> venv 不存在时先建：`python -m venv .\MIO-KITCHEN-SOURCE\.venv`，再 `& $py -m pip install -r .\MIO-KITCHEN-SOURCE\requirements.txt`。

### `build`

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--mode` | `release` | `release` → `DEBUG=False`；`dev` → `DEBUG=True`，产物名追加 `-dev` |
| `--out DIR` | 配置的 `build.outputDir`（`out`） | 输出根目录 |
| `--source DIR` | 环境变量 `MIO_SOURCE_PATH` → 配置的 `engine.sourcePath` | 覆盖引擎源码路径 |
| `--no-zip` | 关 | 不生成 zip |
| `--clean` | 关 | 显式声明清理目标目录。注意：目标目录存在时**总会**先被删除，该参数当前不改变行为 |

> 若版本号已带预发布后缀（如 `0.3.3-rc1`），`dev` 模式不重复追加 `-dev`。

构建流程：

```mermaid
flowchart TB
    a["校验引擎目录<br/>src/core/utils.py + bin"] --> b["清理并创建 out/&lt;dist_name&gt;"]
    b --> c["_copy_cli<br/>复制 mio_cli 包"]
    c --> d["_write_generated<br/>生成 _version.py"]
    d --> e["_copy_engine<br/>AST 依赖闭包"]
    e --> f["_copy_binaries<br/>外部工具"]
    f --> g["_copy_skill<br/>docs/skill/mio-cli"]
    g --> h["启动器 + 配置 + README + LICENSE"]
    h --> i["BUILD-INFO.json"]
    i --> j["可选 zip"]
```

### `version`

`--set` / `--bump` 会校验 SemVer 并写回 `build-config.json`，`--json` 输出结构化结果。版本号只存在于这一处，`buildinfo` 从 `_version.py`（构建期生成）或该配置读取。

## `build-config.json` 字段

| 段 | 键 | 说明 |
| --- | --- | --- |
| `product` | `name` / `version` / `target` | 产物名、版本号、目标平台 |
| `engine` | `sourcePath` / `sourceEnvVar` / `binSubdir` | 引擎路径、覆盖用环境变量名、二进制子目录 |
| `build` | `outputDir` / `makeZip` | 输出根目录、是否生成 zip |
| `environment` | `pythonMinVersion` / `requirements` / `binaries` | 运行期 Python 版本、pip 依赖、需随包分发的 19 个二进制 |

## 关键实现点

- **依赖闭包用 AST 扫描**，不是整目录复制：从 `mio_cli` 的所有 `import src.core.*` 出发递归收集。新增 `import src.core.xxx` 后重新构建即可自动纳入
- **引擎只读**：只 `copy2` 出去，不写回 `MIO-KITCHEN-SOURCE/`
- **仅支持 Windows x64**：`os.name != "nt"` 直接返回 1
- **`sourcePath` 以 `CLI_ROOT`（仓库根）为基准解析**：配置里写的 `../MIO-KITCHEN-SOURCE` 会解析到仓库外，因此实际使用时**必须**设 `MIO_SOURCE_PATH`（见 [AGENTS.md](../AGENTS.md)）
- **AGPL-3.0 合规**：构建时把仓库根的 `LICENSE` 复制进发行包

## 常见问题

| 现象 | 原因 |
| --- | --- |
| `找不到引擎目录` | 未设 `MIO_SOURCE_PATH`，且 `sourcePath` 解析到了仓库外 |
| `找不到二进制目录` | 引擎的 `bin/Windows/AMD64` 缺失，需先初始化引擎 |
| `[警告] 缺少二进制: xxx` | 配置里列了但引擎里没有，不中断构建，但产物会缺工具 |
| `[警告] 未找到 skill 源目录` | `docs/skill/mio-cli/` 缺失，跳过而不中断 |
| `版本号必须是 SemVer 形式` | `--set` 传入非法版本，如 `0.3` 或 `v0.3.2` |

## 相关文档

- 构建与发布的完整说明：[../docs/arch/build-and-release.md](../docs/arch/build-and-release.md)
- 工程约定与检查清单：[../AGENTS.md](../AGENTS.md)
