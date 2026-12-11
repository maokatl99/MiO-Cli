# 引擎集成：只读外部依赖

**这篇解决什么问题**：mio-cli 如何依赖 MIO-KITCHEN 引擎而不修改它？为什么初始化顺序不能乱？有哪些易错点？

## 定位

引擎（`MIO-KITCHEN-SOURCE`）是**外部只读依赖**：

- 不复制进本仓库，不修改其源码。
- 通过 `sys.path` 注入后 `import src.core.*`。
- 所有引擎导入都在函数体内延迟执行。

这与"把引擎作为 pip 包安装"不同——引擎不是标准包，且依赖相对路径下的 `bin/` 二进制。

## 引擎根 4 级解析

```mermaid
flowchart TD
    a["resolve_engine_path()"]
    q1{"CLI_ROOT 自带<br/>src/core/utils.py?"}
    r1["返回 CLI_ROOT<br/>（产物布局）"]
    q2{"环境变量存在?<br/>默认 MIO_SOURCE_PATH"}
    r2["返回环境变量路径"]
    q3{"build-config.json<br/>engine.sourcePath 存在?"}
    r3["相对 CLI_ROOT 解析后返回"]
    r4["返回 CLI_ROOT/../MIO-KITCHEN-SOURCE"]

    a --> q1
    q1 -->|是| r1
    q1 -->|否| q2
    q2 -->|是| r2
    q2 -->|否| q3
    q3 -->|是| r3
    q3 -->|否| r4
```

产物布局下引擎就在包内（`<dist>/src/core/utils.py` 存在），所以第一级直接返回 `CLI_ROOT`；源码树布局下才去读配置。实现见 [buildinfo.py](../../src/mio_cli/buildinfo.py)。

## bootstrap 顺序铁律

这是全项目最容易踩的坑，顺序**不可调换**：

```mermaid
sequenceDiagram
    autonumber
    participant Main as __main__
    participant Env as env
    participant Utils as src.core.utils

    Main->>Env: ORIGINAL_CWD = Path.cwd()
    Note over Env: 先快照用户启动目录
    Main->>Env: bootstrap()
    Env->>Env: os.chdir(SOURCE_ROOT)
    Note over Env: 必须先 chdir 到引擎根
    Env->>Env: sys.path.insert(SOURCE_ROOT)
    Env->>Env: sys.path.insert(PKG_PARENT)
    Env->>Utils: import src.core.utils（预热）
    Note over Utils: 此刻 getcwd() == SOURCE_ROOT<br/>prog_path 正确<br/>tool_bin 正确
    Utils-->>Env: 导入完成
    Env-->>Main: _ready = True
    Main->>Env: 后续 chdir_context(...) 才可进入
```

**为什么顺序如此严格**：

引擎 `MIO-KITCHEN-SOURCE/src/core/utils.py` 在 Windows 下用 `prog_path = getcwd()`，随后派生 `tool_bin = prog_path/bin/<system>/<machine>/`。`call()` 会把 `exe[0]` 前缀成 `tool_bin`。

因此：

- 若在 `chdir(SOURCE_ROOT)` **之前** import utils，`tool_bin` 会被算成启动目录下的 `bin/`，找不到任何二进制。
- 若在某个 `chdir_context(build_dir)` **之内**才第一次 import utils，`tool_bin` 会被算成 `build_dir/bin/`，导致 magiskboot 等全部报"找不到"。

**预热导入**（[env.py](../../src/mio_cli/env.py)）就是为了在正确的 cwd 下完成这一次性求值。这也是为什么所有 `import src.core.*` 都必须写在函数体内、且在 `bootstrap()` 之后。

## safe_engine_call 为什么存在

引擎 `src/core` 内有大量 `sys.exit()` / `exit()`（分布在 `dz.py`、`lpunpack.py`、`ntpiutils/` 等多处）。若直接调用，一次解析失败就会让整个 CLI 进程退出，无法记录为"该分区失败"并继续处理其他分区。

`safe_engine_call` 把 `SystemExit` 转成可捕获的 `EngineExit` 异常：

```text
try:
    return fn(*args, **kwargs)
except SystemExit as exc:
    raise EngineExit(exc.code) from None
```

调用方据此把该分区记为 `failed` 而不中断整体流程。实现见 [env.py](../../src/mio_cli/env.py)。

## ORIGINAL_CWD 的作用

`bootstrap()` 会 `chdir` 到引擎目录。此后所有"用户传入的相对路径"如果直接 `Path(value)`，都会被解析到引擎目录下，导致：

- `--cache out/.tmp` 落到引擎目录。
- 默认输出目录落到引擎目录。

因此必须：

1. 在 `bootstrap()` 前快照 `ORIGINAL_CWD`（[env.py](../../src/mio_cli/env.py)）。
2. 用 `resolve_user_path()` 基于 `ORIGINAL_CWD` 解析相对路径（[env.py](../../src/mio_cli/env.py)）。
3. 缓存根解析同样以 `ORIGINAL_CWD` 为基准（[cache.py](../../src/mio_cli/cache.py)）。

## 引擎副作用规避清单

引擎里有些函数会删源或原地改写，CLI 全部绕开。与 [safety-model.md](safety-model.md) 的"规避清单"互为两面：

| 引擎位置 | 副作用 | CLI 对策 |
| --- | --- | --- |
| `utils.simg2img` | 解 sparse 后删原文件并 rename 覆盖 | 自写 `fsops.to_raw` |
| `utils.img2simg` | 转 sparse 后可能删 raw | `fsops.to_sparse` 输出新名 |
| `utils.Unxz` | 默认删源、静默跳过 | 自写 `fsops.decompress_xz` |
| `utils.img2sdat` | 内部删中间文件 | `fsops.to_dat` 用 `BlockImageDiff` |
| `zstd --rm -d` / `brotli -dj` | 删源 | 去掉 `--rm` / `-j` |
| `opscrypto.main` | 在 cwd 写 `md5sum_pack.md5` | `chdir_context(entry.work)` 包裹 |
| `imgextractor` | 可能写到 OUTPUT 兄弟目录 | `fsops.relocate_if_outside` 搬回 |

## 为什么 sparse 展开要自写

引擎 `lpunpack.SparseImage.unsparse()` 处理 FILL 块（`0xCAC2`）时，先 `truncate` 扩展文件、再 `seek(0, 2)` 写入，导致该块**尺寸翻倍**。若镜像开头恰有一个 1 块的 FILL，整体后移 4096 字节，super 的 `gDla` 魔数从 offset 4096 漂到 8192，而 `utils.gettype()` 的 `is_super()` 读的是 4096，判不出类型。

因此不依赖引擎的展开函数，在 [fsops.to_raw](../../src/mio_cli/fsops.py) 里按 sparse 规范自写展开器：

- RAW（`0xCAC1`）：原样写入
- FILL（`0xCAC2`）：把 4 字节填充值重复铺满 `chunk_sz * blk_sz`
- DONTCARE（`0xCAC3`）：`seek` 制造空洞（等价写零）
- CRC32（`0xCAC4`）：跳过数据
- 尾部补零到 `total_blks * blk_sz`

这样展开出的 raw 在 `@4096` 处仍是 `gDla`，`get_info` 能正确解析出全部分区。

## erofs 回打参数从哪来

erofs superblock 的 UUID、构建时间戳、挂载点都会影响原包一致性（增量 OTA 的哈希、SELinux 前缀、`fsck` 校验），因此回打时必须沿用原值，不能用 mkfs 默认值或打包当时的当前时间。

`extract.erofs -x` 解包时会自动导出 `config/<name>_fs_options`，其中记录了原包的 `-U` / `-T` / `--mount-point` / `-z`：

```
Filesystem created:        Thu Jan  1 08:00:00 1970
Filesystem UUID:           0d0c0fe4-06e5-4dfb-b3d3-195cb0ee7736
mkfs.erofs options:        -zlz4hc -T 0 -U 0d0c0fe4-... --mount-point=/mi_ext_a ...
```

`project.read_fs_options()` 用宽松正则提取这些字段，`_erofs_params()` 按「CLI 参数 > fs_options > 兜底」三级解析，回打产物的 UUID 与原包一致。详见 [data-flow.md#erofs-回打保真](data-flow.md#erofs-回打保真)。

## 引擎 `_get_info` 的 size 错位

`super_info.partition_table[].size` 对 `_b` 槽分区给出的是别的分区的尺寸，例如 `odm_b` 显示 `4451225600`（实为 `product_a`），`product_b` 显示 `715915264`（实为 `system_a`）。

原因在引擎 `MIO-KITCHEN-SOURCE/src/core/lpunpack.py` 的 `get_size(index)`：它直接用 `self.extents[index].num_sectors`，拿分区在 partitions 表中的下标去索引 extents 表。但该镜像 partitions 表 12 条、extents 表仅 6 条（B 槽分区无独立 extent），下标就错位了。

引擎只读不修，因此 `_self_check_rows()` 的「原尺寸」在以下情况按 `0` 处理：分区名以 `_b` 结尾**且**未出现在 `partition_layout` 中（`partition_layout` 只含实际有 extent 的 `_a` 记录，可作判据）。其余情况仍用 `partition_table`。

## 引擎 finally 里的无条件 print

引擎 `lpunpack.get_info` / `get_parts` / `unpack` 在 `finally` 里无条件 `print` 该行，成功路径也会走到，因此 `mio-cli info super.img`、`unpack super.img`、`pack` 的成功输出里会混入 `[Lpunpack] Cannot get info of this super image`。

`env.suppress_lines(*needles)` 上下文管理器临时把 `sys.stdout` 替换为按子串过滤的代理流，退出时恢复。调用点：`unpack._unpack_super`、`listing._load` / `run_info`、`pack._resolve_super_info`。引擎只读，不改。

## 代码锚点

行号不写进文档（必然失效），按「模块 → 入口」定位：

- bootstrap：[env.py](../../src/mio_cli/env.py) 的 `bootstrap`
- safe_engine_call：[env.py](../../src/mio_cli/env.py) 的 `safe_engine_call`
- ORIGINAL_CWD 与 resolve_user_path：[env.py](../../src/mio_cli/env.py) 的 `ORIGINAL_CWD` / `resolve_user_path`
- 引擎根解析：[buildinfo.py](../../src/mio_cli/buildinfo.py) 的 `resolve_engine_path`
- 自写 sparse 展开：[fsops.py](../../src/mio_cli/fsops.py) 的 `to_raw`

## 约束与坑

1. **绝不能把 `import src.core.*` 放到模块顶层**，必须在函数体内、`bootstrap()` 之后。
2. **第一次 import utils 之前不能进入任何 `chdir_context`**，否则 `tool_bin` 算错。
3. **不能直接调用会 `sys.exit` 的引擎函数**，必须经 `safe_engine_call`。
4. **不能直接 `Path(用户相对路径)`**，必须经 `resolve_user_path`。

## 已知限制

- `env.set_tempdir`（[env.py](../../src/mio_cli/env.py)）无调用点；模块文档串声明的"tempfile.tempdir 重定向到缓存盘"在运行期未接线。
- `env.ensure_binaries` 的必需二进制清单（[env.py](../../src/mio_cli/env.py)）为 14 项，不含 `mkfs.f2fs` / `sload.f2fs` / `cpio` / `cygwin1.dll` / `mv`；而构建配置 `build-config.json` 的 `binaries` 列了 19 项。因此 `check` 命令不会报告 f2fs 相关二进制缺失，但 `pack --f2fs-*` 会用到它们。

## 延伸阅读

- 引擎副作用规避的安全视角：[safety-model.md](safety-model.md)
- 构建时如何只打包依赖闭包：[build-and-release.md](build-and-release.md)
