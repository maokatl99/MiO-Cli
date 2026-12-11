# AGENTS.md

面向在本仓库内工作的 AI 代理与协作者的工程约定。人类用户向文档见 [docs/commands.md](docs/commands.md)。

## 项目是什么

**`mio-cli` 是基于 [MIO-KITCHEN-SOURCE](https://github.com/ColdWindScholar/MIO-KITCHEN-SOURCE) 的 CLI 解压包工具。**

MIO-KITCHEN-SOURCE 是 Qt 图形化 ROM 工具；`mio-cli` 基于它的解包/打包引擎，做成专注解包与打包的 CLI 工具：能力同源、产物互通，但没有 GUI，也没有破坏性行为。

由此派生的边界：

- **只保留 `unpack` / `pack` 两条能力**，外加 `list` / `info` / `check` / `cache` 四个旁路命令
- **无 GUI、无 Qt 依赖**
- **非破坏性**：不删除用户文件、不原地改写输入、不对用户目录 `rmtree`
- **引擎（`MIO-KITCHEN-SOURCE`）是只读外部依赖**：不修改、不复制回写

「CLI 工具」不等于「重写」：解包/打包的实际工作仍由引擎完成，本仓库负责编排、安全边界与产物兼容（见下方设计目标）。

### 设计目标

1. **非破坏性**：见下方三条硬约束
2. **产物与原版互通**：`unpack` 产出的**目录结构**与 **`config/` 内容**必须与原版 MIO-KITCHEN GUI 完全兼容——两边项目目录可互相打开、互相打包，不引入 mio-cli 私有格式
3. **回打可复现**：erofs 分区的 UUID / 时间戳 / 挂载点从 `config/<name>_fs_options` 回灌，同一配置两次构建结果一致
4. **可脚本化**：`--json` 下 stdout 只输出单个 JSON，日志走 stderr

#### 兼容性的具体含义（改解包/打包路径前必读）

| 项 | 必须保持的约定 | 常见破坏方式 |
| --- | --- | --- |
| 分区目录名 | 去 A/B 槽后缀：`mi_ext_a/` → `mi_ext/` | 保留 `_a` 后缀 |
| 分区镜像名 | `mi_ext.img`；空 B 槽**不保留** 0 字节占位 | 产出 `mi_ext_a.img` / 留下 0 字节 `_b.img` |
| `config/parts_info` | `{分区名: 类型}`，super 元数据内嵌在 `super_info` 键 | 只写独立文件、不写内嵌键 |
| super 元数据 | **双写** `config/super_info` + `parts_info["super_info"]` | 只写一处，GUI 读不到 |
| erofs 配置 | `config/<name>_fs_config` / `_file_contexts` / `_fs_options` / `_size.txt`，`<name>` 已去槽后缀 | 改文件名、加前缀、保留 `_a` |
| 元数据键 | `super_info` / `dat_ver` / `_` 前缀视为元数据，读取时过滤 | 当作分区名参与打包 |

`super_info` 内的 `_source`（`name` / `size` / `mtime`）记录来源镜像指纹，`pack` 时与项目内源 `super.img` 比对 `metadata_slot_count` 与各分区 `size`，不一致即拒绝重建（`--force-super-info` 可强制沿用）。旧格式无 `_source` 时只 WARN。

读写 super 元数据的唯一入口是 `Project.read_super_info()` / `Project.write_super_info()`；槽名对齐由 `unpack._normalize_slot_names()` 完成。详见 [docs/arch/data-flow.md](docs/arch/data-flow.md#解包产物结构与原版-gui-的兼容性)。

目标 1（非破坏性）展开为三条硬约束：

1. **输入只读**：所有中间产物写 CACHE，产物经原子释放（`.{name}.mio-part` + `os.replace`）落 OUTPUT
2. **删除只有一条合法路径**：`cache.guard_delete`（位于 cacheRoot 内 + `manifest.owner == "mio-cli"` + 索引已登记）
3. **引擎调用必须包 `env.safe_engine_call`**：`src/core` 内有大量 `sys.exit`，不包装会直接杀掉进程

## 目录结构

| 路径 | 说明 | 可写 |
| --- | --- | --- |
| `src/mio_cli/` | CLI 源码包（14 个模块 + `__init__.py`） | 是 |
| `src/lang/` | 语言文件（`en.json` / `zh-CN.json`），构建时随包分发 | 是 |
| `src/mio-cli` / `src/mio-cli.cmd` | 源码树启动器（sh / cmd） | 是 |
| `src/mio-cli.json` | 运行期配置（缓存、cpio 实现、jobs 等） | 是 |
| `scripts/build.py` | 统一构建与版本管理脚本 | 是 |
| `scripts/build-config.json` | 版本号、引擎路径、二进制清单的**唯一来源** | 是 |
| `docs/` | 指令手册 + 架构文档 | 是 |
| `MIO-KITCHEN-SOURCE/` | 引擎（独立 git 仓库），只读引用 | **否** |
| `test/` | 本地测试镜像目录（不入库，需自行准备） | 只读 |
| `out/` | 构建产物，已忽略 | 生成物 |
| `.tmp/` | 临时目录，已忽略 | 生成物 |

根目录**不放源码文件**。`src/`、`scripts/` 直接位于仓库根。

## 运行

需要 Python 3.10+（与 `scripts/build-config.json` 的 `pythonMinVersion` 一致）。示例假定引擎目录下已有虚拟环境 `MIO-KITCHEN-SOURCE\.venv`；没有就先建一个：

```powershell
python -m venv .\MIO-KITCHEN-SOURCE\.venv
.\MIO-KITCHEN-SOURCE\.venv\Scripts\python.exe -m pip install -r .\MIO-KITCHEN-SOURCE\requirements.txt
```

```powershell
# 方式一：启动器（自动设 PYTHONPATH）
$env:MIO_SOURCE_PATH = "$PWD\MIO-KITCHEN-SOURCE"
.\src\mio-cli.cmd --version

# 方式二：直接调用（需自己设 PYTHONPATH 与引擎路径）
$env:PYTHONPATH = "$PWD\src"
$env:MIO_SOURCE_PATH = "$PWD\MIO-KITCHEN-SOURCE"
& .\MIO-KITCHEN-SOURCE\.venv\Scripts\python.exe -m mio_cli check
```

**`MIO_SOURCE_PATH` 必须显式设置**。原因：`scripts/build-config.json` 的 `engine.sourcePath` 为 `../MIO-KITCHEN-SOURCE`，而 `buildinfo` 以 `CLI_ROOT`（= 仓库根）为基准解析，会解析到仓库的上一级目录（通常不存在）。设置该环境变量可覆盖；若要让默认路径自洽，应把 `sourcePath` 改为 `MIO-KITCHEN-SOURCE`。

验证环境是否就绪：

```powershell
& .\MIO-KITCHEN-SOURCE\.venv\Scripts\python.exe -m mio_cli check   # 退出码 0 = 二进制齐全
```

## 构建与版本

**构建前必须先询问用户本次的版本号**。不要自行决定版本号，也不要默认执行 `version --bump` 自增——版本号由用户指定，代理确认后再构建。

release 与 dev 走同一套流程，仅参数不同（`dev` → `DEBUG=True`，产物名带 `-dev`）：

```powershell
$env:MIO_SOURCE_PATH = "$PWD\MIO-KITCHEN-SOURCE"
$py = ".\MIO-KITCHEN-SOURCE\.venv\Scripts\python.exe"

& $py scripts\build.py build --mode release --clean
& $py scripts\build.py build --mode dev --no-zip
& $py scripts\build.py version                # 打印当前版本
& $py scripts\build.py version --bump patch   # 自增并写回 build-config.json
```

版本号只存在于 `scripts/build-config.json` 的 `product.version`；`buildinfo` 经 `_version.py`（构建期生成）或该配置读取，不存在第二处。

产物只包含 AST 依赖闭包内的引擎文件，不是整个 `src/`。新增 `import src.core.xxx` 后重新构建即可自动纳入。

## 代码约定

**分层**（依赖只能向下）：

| 层 | 模块 |
| --- | --- |
| 命令层 | `__main__` |
| 编排层 | `unpack` / `pack` / `listing` |
| 领域层 | `cache` / `paths` / `report` / `project` / `fsops` |
| 基础设施层 | `env` / `buildinfo` / `config` / `i18n` / `language` |

**延迟导入是铁律**：所有 `import src.core.*` 必须写在函数体内，且在 `bootstrap()` 之后。Windows 下引擎 `utils.py` 用 `getcwd()` 算 `tool_bin`，导入时机决定二进制能否被找到。

`bootstrap()` 的顺序不可调整：

```
快照 ORIGINAL_CWD → chdir(SOURCE_ROOT) → 注入 sys.path → 预热 import src.core.utils
```

预热导入必须发生在任何 `chdir_context` 之前，否则 `tool_bin` 会指向临时构建目录。

**其他约定**：

- `i18n` / `language` / `project` / `config` / `buildinfo` 不依赖任何其他 `mio_cli` 模块，是零依赖的最底层；`paths` 只额外依赖 `i18n`，`report` / `fsops` 依赖 `env` 与 `i18n`，三者都不得反向引用编排层
- `report` 只允许依赖 `env.REAL_STDOUT`；`--json` 下日志走 stderr，stdout 只输出单个 JSON
- 用户传入的相对路径一律经 `env.resolve_user_path()`（基于 `ORIGINAL_CWD`），因为 `bootstrap()` 已改变 cwd
- 目录指纹**只用** `abspath|dir`，不含 mtime；否则 pack 缓存永不命中
- 引擎里会删源或原地改写的函数（`utils.simg2img`、`utils.Unxz`、`zstd --rm` 等）一律绕开，见 [docs/arch/safety-model.md](docs/arch/safety-model.md)
- **erofs 回打参数一律从 `config/<name>_fs_options` 回灌**（UUID / 时间戳 / 挂载点），禁止硬编码或取当前时间；统一走 `project.read_fs_options()` + `PackJob._erofs_params()`。`--utc` 判定必须用 `is not None`（`--utc 0` 合法）
- 过滤引擎无条件的诊断 print 用 `env.suppress_lines(*needles)`，不要改引擎源码
- **用户可见文案一律走 `i18n.t("键", 具名参数)`**，主程序不内嵌任何语言；`src/lang/zh-CN.json` 是基准文件，其他语言（当前 `en.json`）都是它的翻译。新增文案时先改 `zh-CN.json`，再同步翻译到其他语言并保持键集合完全一致。locale 检测与映射集中在 `language.py` 的 `ROUTES` 表里
- **解包产物必须与原版 GUI 互通**：super 元数据双写（`config/super_info` + `parts_info` 的 `super_info` 键），统一走 `Project.read_super_info()` / `write_super_info()`；A/B 槽镜像去 `_a` 后缀、空 B 槽不保留占位（`unpack._normalize_slot_names()`）

## 改代码前的检查清单

1. 新增镜像类型 → 改三处：写 handler、注册 `IMAGE_HANDLERS`、补 `VERIFY_RULES`
2. 新增外部二进制 → 同步两处清单：`build-config.json` 的 `binaries` 与 `env.ensure_binaries` 的 `required`（当前 19 vs 14，口径不一致，`check` 不会报 f2fs 相关缺失）
3. 新增 CLI 参数 → `__main__.build_parser()` 加参数，并更新 [docs/commands.md](docs/commands.md)
4. 新增用户可见文案 → 走 `i18n.t()`，先改 `src/lang/zh-CN.json`（基准），再同步翻译到其他语言
5. 改了对外行为 → 同步 `docs/` 对应章节

详细接入点见 [docs/arch/extending.md](docs/arch/extending.md)。

## 已知限制（写代码时不要假设它们生效）

- `unpack --all` 不改变行为（`all_parts` 形参只被赋值、未读取）
- `pack --jobs` 无效（`run_pack` 的 `jobs` 形参未使用）；`unpack --jobs` 仅作用于 payload 解包
- `env.set_tempdir`、`buildinfo.bin_subdir`、`fsops.merge_segments`、`cache.GLOBAL_LOCK_NAME`、`CACHE/release/` 均无调用点
- `config.py` 的 `selinux_patch` 无调用点
- **引擎 `_get_info` 的 `partition_table[].size` 对 `_b` 槽分区错位**（`lpunpack.get_size` 用 partitions 下标索引 extents 表，两表条目数不等）。依赖原尺寸时必须用 `partition_layout` 判空槽，见 [docs/arch/engine-integration.md](docs/arch/engine-integration.md)
- `extract.erofs -x` 会导出 `config/<name>_fs_options`；若缺失，`unpack` 只 WARN 不失败，回打时该分区将退回默认 UUID

## 许可证

本项目以 **AGPL-3.0-only** 发布（仅限 AGPLv3，不含 "or later"），全文见 [LICENSE](LICENSE)。

`LICENSE` 必须是**未经修改的标准 AGPL-3.0 原文**，否则 GitHub 无法识别许可证标识。版权声明、only 限定与依赖说明写在 [README.md](README.md) 的「许可证」小节，不要往 `LICENSE` 里加自定义前言。

- 新增源文件时不要擅自改成其他许可证，也不要在文件头写 "or (at your option) any later version"
- 引擎 `MIO-KITCHEN-SOURCE/` 同样以 **AGPL-3.0** 发布，本仓库仅作只读外部依赖引用（不修改、不复制回写其源码）；许可证与引擎一致，不存在跨许可证组合风险
- AGPL 第 13 条（Remote Network Interaction）适用：若把修改版作为网络服务对外提供，须向使用者提供对应源码
- 发行包必须包含 `LICENSE` 全文：`scripts/build.py` 构建时会从仓库根复制

## 文档索引

- 指令手册：[docs/commands.md](docs/commands.md)
- 架构文档入口：[docs/arch/README.md](docs/arch/README.md)
- 非破坏性边界：[docs/arch/safety-model.md](docs/arch/safety-model.md)
- 数据流（解包/打包/super）：[docs/arch/data-flow.md](docs/arch/data-flow.md)
- 引擎集成与 bootstrap 铁律：[docs/arch/engine-integration.md](docs/arch/engine-integration.md)
- 构建与发布：[docs/arch/build-and-release.md](docs/arch/build-and-release.md)

## 仓库状态提示

- 仓库根是 git 仓库；`MIO-KITCHEN-SOURCE/` 是**独立的 git 仓库**，已在 `.gitignore` 中排除，只读引用，不要提交它的任何改动
- `test/`、`out/`、`.tmp/`、`boot/`、`logo/`、`vbmeta/`、`partitions/` 均被 `.gitignore` 忽略，不要在里面放需要提交的内容
- 本仓库无 lint / 格式化配置（无 `pyproject.toml`、`ruff.toml` 等），保持与现有代码风格一致即可
- 问题反馈模板在 [.github/ISSUE_TEMPLATE/](.github/ISSUE_TEMPLATE/)，新建 issue 时 GitHub 会自动套用
