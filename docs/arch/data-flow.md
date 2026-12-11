# 数据流：解包与打包链路

**这篇解决什么问题**：一次 `unpack` 和一次 `pack` 从入口到产物落地，经过哪些阶段、写哪些缓存目录、在哪里做类型分发。

## 解包六阶段

mio-cli 的解包流水线固定为六阶段，这是全项目的核心不变量：

```mermaid
flowchart LR
    s1["1 接收<br/>接收解包文件"]
    s2["2 审查<br/>目标文件与释放目录"]
    s3["3 准备缓存<br/>.tmp 可指定"]
    s4["4 中间产物<br/>全部落缓存"]
    s5["5 释放<br/>原子落盘 OUTPUT"]
    s6["6 产物核对<br/>按类型校验"]

    s1 --> s2 --> s3 --> s4 --> s5 --> s6
```

每个阶段都有明确的边界：审查不通过时**一个文件都不写**；中间产物绝不落在 OUTPUT；释放必须走原子替换；核对失败计入退出码。

## unpack 完整时序

```mermaid
sequenceDiagram
    autonumber
    participant User as 用户
    participant Main as __main__
    participant Env as env
    participant Job as run_unpack
    participant Paths as paths
    participant Cache as cache
    participant FS as fsops
    participant Eng as 引擎 src.core
    participant Out as OUTPUT

    User->>Main: mio-cli unpack input.img
    Main->>Env: 记录 ORIGINAL_CWD
    Main->>Env: bootstrap()
    Note over Env: chdir(SOURCE_ROOT)<br/>sys.path 注入<br/>预热 import src.core.utils
    Main->>Main: --json 时 sys.stdout = sys.stderr
    Main->>Main: resolve_user_path(input)
    Main->>Job: run_unpack(input, output, cache, ...)

    Job->>Cache: resolve_cache_root(create=not dry_run)
    Cache-->>Job: CACHE_ROOT
    Job->>Paths: inspect_unpack(input, output, cache)
    alt 审查有问题
        Paths-->>Job: problems
        Job-->>User: 返回码 2（未写任何文件）
    end
    Job->>Paths: check_space(...)
    alt 空间不足
        Paths-->>Job: problems
        Job-->>User: 返回码 2
    end
    alt dry-run
        Job-->>User: 打印计划，不创建目录
    end

    Job->>Cache: open(input, "unpack", output)
    Note over Cache: taskKey = stem-fp8
    Job->>Cache: lock.acquire()
    Job->>Cache: stage_set("inspected")
    Job->>Cache: stage_set("staged")
    Job->>FS: copy_in(input, CACHE/originals)
    Job->>Eng: gettype(input)
    Eng-->>Job: kind

    alt 容器类型
        Job->>Cache: 解到 CACHE/extract/kind/
        Job->>Job: _process_dir 递归处理镜像
    else 普通镜像
        Job->>FS: copy_work 到 CACHE/work/src/
        Job->>Job: _handle_image
    end

    Job->>Cache: stage_set("extracted")
    loop 每个分区
        Job->>Eng: 解包到 CACHE/work/name
        Job->>FS: release 原子释放
        FS->>Out: .name.mio-part → os.replace
    end
    Job->>Cache: stage_set("released")
    Job->>Job: 产物核对 VERIFY_RULES
    Job->>Cache: stage_set("verified")
    Job-->>User: report.emit() 返回 0/1
    Note over Job,Cache: finally: lock.release()
```

图里有一处容易忽略：**所有中间产物都发生在 `CACHE/work` 与 `CACHE/extract`，只有第 5 阶段才通过 `fsops.release` 触碰 OUTPUT**。审查与空间预检都排在缓存创建之前，因此失败时不会留下任何目录。

## 镜像类型分发决策树

拿到一个镜像后，`_handle_image` 按固定优先级判断怎么处理：

```mermaid
flowchart TD
    start["_handle_image(name, img)"]
    gettype["gettype(img)"]
    unknown{"fnf / fne / unknown?"}
    skip1["跳过并记录 skipped"]
    sparse{"sparse?"}
    toraw["fsops.to_raw → CACHE/tmp"]
    reget["重新 gettype(raw)"]
    stillUnknown{"仍未知?"}
    releaseRaw["直接释放 raw 到 OUTPUT"]
    vbmeta{"vbmeta?"}
    patch{"--patch-vbmeta?"}
    skip2["跳过（默认不碰）"]
    copyVb["复制到 CACHE/work/vbmeta<br/>Vbpatch.disavb → 释放"]
    special{"super / payload / update.app?"}
    collect["解到 CACHE/work 根<br/>_collect_from_work"]
    handlers{"IMAGE_HANDLERS 命中?"}
    runHandler["_unpack_xxx → CACHE/work/name"]
    skip3["不支持，记录 skipped"]

    start --> gettype --> unknown
    unknown -->|是| skip1
    unknown -->|否| sparse
    sparse -->|是| toraw --> reget --> stillUnknown
    stillUnknown -->|是| releaseRaw
    stillUnknown -->|否| vbmeta
    sparse -->|否| vbmeta
    vbmeta -->|是| patch
    patch -->|是| copyVb
    patch -->|否| skip2
    vbmeta -->|否| special
    special -->|是| collect
    special -->|否| handlers
    handlers -->|是| runHandler
    handlers -->|否| skip3
```

决策树的顺序不能随意调整，两个关键点：

1. **`sparse` 必须先转 raw 再重新判型**。因为 sparse 只是"打包方式"，其真实类型可能是 super、ext、dtbo……只有展开后才能 `gettype` 出来。若不这样做，sparse 的 super 会被当成未知类型直接跳过。
2. **`vbmeta` 排在 `super` 之前**。vbmeta 默认完全不碰（除非显式 `--patch-vbmeta`），这是非破坏性原则的直接体现。

## 打包主流程

```mermaid
flowchart TD
    entry["run_pack(project, output, ...)"]
    inspect["inspect_pack<br/>必须有 config/parts_info"]
    pick{"显式 --partitions?"}
    auto["自动推断：<br/>有解包目录的分区<br/>+ super（若有元数据）"]
    explicit["使用指定列表"]
    space["check_space_dirs"]
    dry{"--dry-run?"}
    dryOut["打印计划<br/>+ erofs 参数预览"]
    openCache["CacheManager.open + lock"]
    normal["逐分区打包<br/>boot/dtbo/logo/erofs/f2fs/ext"]
    finalize["_finalize_image<br/>raw/sparse/dat/br"]
    superQ{"chosen 含 super?"}
    superPack["_pack_super(normal)"]
    vb{"--patch-vbmeta?"}
    patchVb["_patch_vbmeta_files"]
    verify["产物核对<br/>+ 自检对照表"]
    emit["report.emit"]

    entry --> inspect --> pick
    pick -->|是| explicit
    pick -->|否| auto
    explicit --> space
    auto --> space
    space --> dry
    dry -->|是| dryOut
    dry -->|否| openCache
    openCache --> normal --> finalize --> superQ
    superQ -->|是| superPack
    superQ -->|否| vb
    superPack --> vb
    vb -->|是| patchVb --> verify
    vb -->|否| verify
    verify --> emit
```

打包与解包最大的结构差异是：**`super` 必须最后执行**，因为它把其他分区的打包产物作为输入。所以 `PackJob.run` 先把 `super` 从待办列表里剥离，等所有普通分区都完成、产物已落到 `CACHE/work` 后，再组装 super。

## erofs 回打保真

erofs 分区的 UUID、时间戳、挂载点不能随机生成，否则回刷后与原包不一致（影响增量更新、SELinux 前缀、`fsck` 校验）。`_pack_erofs` 按三级优先级逐项解析：

```mermaid
flowchart TD
    n["_erofs_params(name)"]
    o["read_fs_options(name)<br/>解析 config/&lt;name&gt;_fs_options"]
    u{"--erofs-uuid?"}
    u1["具体值 → cli"]
    u2["random → uuid4"]
    u3["fs_options 的 -U → fs_options"]
    u4["不传 -U → default"]
    m{"--mount-point?"}
    m1["/PATH → cli"]
    m2["name → /&lt;分区全名&gt;"]
    m3["fs_options 的 --mount-point"]
    m4["/&lt;剥槽后缀&gt; → default"]
    t{"--utc?"}
    t1["显式值 → cli"]
    t2["fs_options 的 -T"]
    t3["当前时间 → default"]

    n --> o --> u
    u -->|具体 UUID| u1
    u -->|random| u2
    u -->|auto| u3
    u3 -.->|缺失| u4
    n --> m
    m -->|以 / 开头| m1
    m -->|name| m2
    m -->|auto| m3
    m3 -.->|缺失| m4
    n --> t
    t -->|is not None| t1
    t -->|auto| t2
    t2 -.->|缺失| t3
```

约束：

- `--utc` 的判定必须用 `is not None`，不能用真值判断——`--utc 0`（1970-01-01）是合法的固定时间戳。
- `--mount-point` 传显式路径会打印 WARN：若与 `config/<name>_file_contexts` 的前缀不一致，SELinux 标签会错位。mio-cli 不重写 file_contexts，这属于系统层改动。
- 解析结果（含来源标注 `cli` / `fs_options` / `random` / `default`）在 `--dry-run` 时打印，并存入 `_erofs_used`，供打包后的自检表展示。

## 打包后自检对照表

产物核对阶段额外输出每个分区的「原尺寸 / 新尺寸 / 偏差 / UUID」：

| 列 | 来源 |
| --- | --- |
| 原尺寸 | ① `super_info.block_devices[].size`（super）② `super_info.partition_table[].size` ③ `config/<name>_size.txt` |
| 新尺寸 | 产物文件 `stat().st_size` |
| 偏差 | `(新-原)/原*100`；原尺寸为 0 时显示 `—` |
| UUID | erofs 实际传给 mkfs 的 `-U` 值；非 erofs 为 `—` |

偏差**仅在变大超过 10%** 时标记 `!`（有塞不进 super 的风险）；变小是压缩率差异，属正常。`--json` 下写入 `compare` 字段，同时落到 `manifest.json`。

> **引擎 `_get_info` 的 size 错位 bug**：`super_info.partition_table[].size` 对 `_b` 槽分区不可信（引擎 `lpunpack.py` 的 `get_size(index)` 直接取 `self.extents[index].num_sectors`，而 extents 表条目少于 partitions 表）。因此当分区名以 `_b` 结尾且不在 `partition_layout` 中时，原尺寸按 `0` 处理。引擎只读，不修。

## 解包产物结构与原版 GUI 的兼容性

mio-cli 的解包产物按原版 MIO-KITCHEN GUI 的约定生成，两边的项目目录可以互相打开与打包（约定见下表）。

| 项 | 约定 |
| --- | --- |
| `config/parts_info` | `{分区名: 类型}`；元数据键 `super_info` / `dat_ver` 与 `_` 前缀键由 `read_parts()` 过滤掉 |
| super 元数据 | **双写**：独立文件 `config/super_info` + `parts_info` 内的 `super_info` 键 |
| super 元数据读取 | 优先独立文件，回退 `parts_info` 内嵌键（`Project.read_super_info()`） |
| A/B 槽命名 | 解 super 后 `mi_ext_a.img` → `mi_ext.img`；0 字节 `mi_ext_b.img` 直接删除（对齐 `projects.py`） |
| erofs 配置 | `config/<name>_fs_config` / `_file_contexts` / `_fs_options` / `_size.txt`，`<name>` 为去槽后缀名 |

命名对齐由 `_normalize_slot_names()` 完成，紧跟在 `lpunpack.unpack` 之后。这样后续 `extract.erofs -x` 导出的 config 文件名也是去后缀的，回打时 `read_fs_options()` 能直接命中。

> 用户按原分区名过滤（`--partitions mi_ext_a`）仍然有效：`_collect_from_work` 会同时接受 `mi_ext` 与 `mi_ext_a`。

## super 动态分区组装

`_pack_super` 忠实按 `super_info` 重建 lpmake 命令：

```mermaid
flowchart TD
    a["_resolve_super_info()"]
    a1{"super_info 存在?<br/>config/super_info<br/>或 parts_info 内嵌"}
    a2["直接读取"]
    a3["现场读源 super.img<br/>sparse 先 to_raw<br/>get_info 后回写两处"]
    b["判定布局<br/>B 槽有镜像 → ab<br/>B 槽为空 → virtual-ab<br/>无槽后缀 → single<br/>（与 partition_table 的 _b 条目一致）"]
    c["确定主 group 前缀<br/>--super-group 优先<br/>否则取首个非 default group 去槽后缀"]
    d["收集分区条目<br/>single 合并 _a/_b<br/>ab 保留原名"]
    e["计算最小尺寸<br/>1MiB 元数据 + Σ(每镜像 1MiB 对齐)<br/>与 info_size / --super-size 取 max"]
    f["声明 group<br/>--group name:min(max_size, size)"]
    g["逐分区 --partition + --image<br/>无镜像 → 0 大小占位"]
    h{"layout 与开关"}
    i["virtual-ab → --virtual-ab"]
    j["--super-sparse → --sparse"]
    k["lpmake --out CACHE/work/super.img"]
    l["_release 到 OUTPUT<br/>不经过 --format 转换"]

    a --> a1
    a1 -->|是| a2 --> b
    a1 -->|否| a3 --> b
    b --> c --> d --> e --> f --> g --> h
    h --> i --> k
    h --> j --> k
    k --> l
```

几个不能省略的约束：

- **块设备大小须为 4096 整数倍**，分区起始须 1MiB 对齐，元数据区预留 1MiB。这三条来自 liblp 的硬性要求，不满足 lpmake 直接失败。
- **仅 B 槽允许 0 大小占位**：`_b` 槽无镜像时声明为 0 大小；`_a` 槽或无槽后缀分区缺镜像属致命错误，直接失败退出。绝不能拿 A 槽镜像冒充 B 槽。
- **产出后自检**：读回产物元数据，断言「有镜像的分区非空、空槽为 0」。
- **元数据来源校验**：`config/super_info` 的 `_source` 与现场源 `super.img` 比对 `metadata_slot_count` 与分区 `size`，不一致拒绝重建（`--force-super-info` 可强制沿用）。
- **super 的 raw/sparse 由 lpmake 的 `--sparse` 决定**，所以不走 `_finalize_image`，避免二次转换。

## 缓存目录布局

`CACHE_ROOT/<taskKey>/` 下的固定结构（详见 [cache-system.md](cache-system.md)）：

| 目录 / 文件 | 内容 | 写入点 |
| --- | --- | --- |
| `originals/` | 输入原始副本 | `fsops.copy_in`（[unpack.py](../../src/mio_cli/unpack.py)） |
| `tmp/` | zstd/brotli/xz 解压件、`to_raw` 产物 | `unpack._prepare_*` |
| `work/` | 各分区解包目录、`work/src/` 输入副本、`work/config/super_info` | 各 `_unpack_xxx` / `_pack_xxx` |
| `extract/` | 容器解包根 `extract/<kind>/` | `_extract_container`（[unpack.py](../../src/mio_cli/unpack.py)） |
| `release/` | 已声明但当前未实际使用 | [cache.py](../../src/mio_cli/cache.py) |
| `manifest.json` | 状态机 + steps + artifacts + 输入指纹 | `CacheEntry.save` |
| `.lock` | 任务锁（pid / argv / host） | `CacheLock.acquire` |

## 代码锚点

行号不写进文档（必然失效），按「模块 → 入口」定位：

- 六阶段主函数：`unpack.run_unpack`
- 类型分发：`unpack.UnpackJob` 的 handler 分派
- 镜像 handler 注册表：`unpack.IMAGE_HANDLERS`
- 打包主函数：`pack.run_pack`
- erofs 参数解析：`pack.PackJob._erofs_params`
- erofs 打包：`pack.PackJob._pack_erofs`
- 自检对照表：`pack.PackJob._self_check_rows`
- super 组装：`pack.PackJob._pack_super`
- 格式收敛：`pack.PackJob._finalize_image`

## 约束与坑

1. **审查必须先于缓存创建**。`resolve_cache_root(create=not dry_run)` 的 `create` 参数就是为此存在——`--dry-run` 不能留下目录。
2. **`--clean-cache` 必须先释放锁再清理**（[unpack.py](../../src/mio_cli/unpack.py)），否则三重护栏会判定"占用中"而拒绝删除。
3. **super 绝不能与其他分区并行打包**，它依赖产物。
4. **`_finalize_image` 不适用于 super**，super 的格式由 lpmake 决定。

## 已知限制

- `run_unpack` 的 `all_parts` 形参（[unpack.py](../../src/mio_cli/unpack.py)）与 `UnpackJob.merge`（[unpack.py](../../src/mio_cli/unpack.py)）只被赋值、未在流程中读取：`--all` 目前不改变行为；`--merge` 仅影响 `paths.inspect_unpack` 的空目录校验。
- `run_pack` 的 `jobs` 形参（[pack.py](../../src/mio_cli/pack.py)）未在函数体内使用，`PackJob` 也不接收它。
- `resume` 形参只落在签名上，实际续跑判定仅靠 `step_done("copy_input")`（[unpack.py](../../src/mio_cli/unpack.py)）。
- `pack.py` 导入的 `DIR_TYPES` 未使用。
- `CACHE/release/` 目录已声明但未实际使用，释放直接由 `fsops.release` 写 OUTPUT。

## 延伸阅读

- 三区模型与越界规则：[safety-model.md](safety-model.md)
- 缓存指纹与状态机：[cache-system.md](cache-system.md)
