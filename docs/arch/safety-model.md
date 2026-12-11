# 安全模型：非破坏性边界

**这篇解决什么问题**：mio-cli 如何保证绝不删除用户文件、绝不改写输入？这些保证落在哪些代码上，边界在哪里？

## 第一原则

> **CLI 不含任何破坏性代码**——不删除用户文件、不原地改写输入、不对用户目录做 rmtree。

这是硬约束，不是"尽量小心"。原版 GUI 里的"解包后删镜像"「原地改 vbmeta 第 123 字节」「打包删原 boot」等操作在这里都不存在，一律采用「只读输入 + 副本工作 + 原子释放」。

## 三区隔离

```mermaid
flowchart LR
    subgraph INPUT["INPUT（只读）"]
        inputFile["输入镜像 / ROM 包"]
    end

    subgraph CACHE["CACHE（可写，可回收）"]
        originals["originals 输入副本"]
        tmp["tmp 解压/转码中间件"]
        work["work 解包与打包工作区"]
        extract["extract 容器解包根"]
    end

    subgraph OUTPUT["OUTPUT（产物）"]
        artifacts["解包目录 / 打包镜像"]
    end

    inputFile -->|"只读复制"| originals
    originals --> tmp
    tmp --> work
    extract --> work
    work -->|"原子释放"| artifacts

    inputFile -.->|"禁止直接写入"| INPUT
    CACHE -.->|"禁止作为输出"| OUTPUT
```

三个区域的边界由 [paths.py](../../src/mio_cli/paths.py) 的审查函数强制。图中两条虚线禁令：INPUT 永远不被写入（包括不被引擎原地改写），CACHE 与 OUTPUT 不能互相嵌套（除一个例外）。

## 越界审查规则

`inspect_unpack` 与 `inspect_pack` 在**任何文件操作之前**执行，任一规则不满足即返回码 2，且不写任何文件：

| # | 规则 | 位置 |
| --- | --- | --- |
| 1 | 输入必须存在且是文件、非空 | [paths.py](../../src/mio_cli/paths.py) |
| 2 | 释放目录存在但不是目录 → 拒绝 | 同上 |
| 3 | 释放目录非空且未加 `--merge` → 拒绝 | 同上 |
| 4 | `input ∈ output`（输入在输出目录内）→ 拒绝 | 同上 |
| 5 | `cache == output` → 拒绝 | 同上 |
| 6 | `cache == input` → 拒绝 | 同上 |
| 7 | `output ∈ cache`（输出在缓存内）→ 拒绝 | 同上 |
| 8 | `cache ∈ output` → **仅允许缓存目录名为 `.tmp`** | [paths.py](../../src/mio_cli/paths.py) |
| 9 | `pack`：项目目录必须有 `config/parts_info` | [paths.py](../../src/mio_cli/paths.py) |

规则 8 的例外是为了兼容"缓存放在项目目录下的 `.tmp`"这一常见用法，同时禁止把任意子目录当作缓存根（避免误删项目内容）。

## 原子释放

产物写入 OUTPUT 时不是直接 `copy` 到目标路径，而是"先写临时兄弟、再原子替换"：

```mermaid
flowchart TD
    a["release(src, dst, overwrite)"]
    b{"dst 已存在?"}
    c{"overwrite?"}
    d["抛 ReleaseSkipped<br/>记为 skipped（非失败）"]
    e["清理残留的 .dst.mio-part"]
    f["复制 src → .dst.mio-part"]
    g{"dst 已存在且 overwrite?"}
    h["删除旧 dst"]
    i["os.replace(.dst.mio-part, dst)"]
    j["返回 dst"]

    a --> b
    b -->|是| c
    c -->|否| d
    c -->|是| e
    b -->|否| e
    e --> f --> g
    g -->|是| h --> i
    g -->|否| i
    i --> j
```

好处是：即使释放中途进程被杀，目标路径要么是"旧的完整文件"，要么是"新的完整文件"，不会出现半截文件。临时文件名带 `.mio-part` 后缀且以 `.` 开头，便于识别与清理。实现见 [fsops.py](../../src/mio_cli/fsops.py)。

## 三重删除护栏

缓存清理（`cache clean` / `cache gc` / `--clean-cache`）是唯一允许删除的操作。每次删除前必须同时满足三个条件，任一不满足即拒绝：

```mermaid
flowchart TD
    start["guard_delete(path)"]
    g1{"1 位于 cacheRoot 内?<br/>resolved.parent == root"}
    g2{"2 manifest.owner<br/>== 'mio-cli'?"}
    g3{"3 索引已登记?<br/>index.registered(name)"}
    allow["允许删除"]
    deny["拒绝并跳过"]

    start --> g1
    g1 -->|否| deny
    g1 -->|是| g2
    g2 -->|否| deny
    g2 -->|是| g3
    g3 -->|否| deny
    g3 -->|是| allow
```

这三重护栏的意义：

1. **位置约束**：只删缓存根的直接子目录，防止路径穿越删到外部。
2. **归属标记**：`manifest.json` 里的 `owner` 必须是 `mio-cli`，防止误删其他工具生成的目录。
3. **索引登记**：只有本工具登记在 `.mio-cache.json` 的条目才可删，防止删到用户手工放进来的目录。

实现见 [cache.py](../../src/mio_cli/cache.py)。另外清理前还要确认任务锁未被占用——所以 `--clean-cache` 必须先 `entry.lock.release()` 再清理。

## 刻意规避的引擎破坏函数

引擎 `src/core` 里有若干函数会**删除源文件**或**原地改写**。CLI 全部绕开，改用自写实现：

| 引擎函数 | 原行为 | CLI 替代 |
| --- | --- | --- |
| `utils.simg2img` | 解 sparse 后删原文件并 rename 覆盖 | `fsops.to_raw`（自写展开器，不删源） |
| `utils.img2simg` | 转 sparse 后可能删 raw | `fsops.to_sparse`（输出新文件名，保留 raw） |
| `utils.Unxz` | 默认 `remove_src=True`，且静默跳过 | `fsops.decompress_xz`（自写 lzma 流式解压） |
| `utils.img2sdat` | 内部会删中间文件 | `fsops.to_dat`（用 `BlockImageDiff`，临时件落缓存） |
| `zstd --rm -d` | `--rm` 删除源 | 去掉 `--rm` |
| `brotli -dj` | `-j` 即 `--rm` | 去掉 `-j` |

这张表与 [engine-integration.md](engine-integration.md) 的"引擎副作用清单"是同一问题的两面：那篇讲引擎**为什么**会出错，这篇讲 CLI **如何**绕开。

## 代码锚点

行号不写进文档（必然失效），按「模块 → 入口」定位：

- 三区模型与审查：[paths.py](../../src/mio_cli/paths.py) 的 `inspect_unpack` / `inspect_pack`
- 原子释放：[fsops.py](../../src/mio_cli/fsops.py) 的 `release`
- 三重护栏：[cache.py](../../src/mio_cli/cache.py) 的 `guard_delete`
- 非破坏解压：[fsops.py](../../src/mio_cli/fsops.py) 的 `decompress_*`
- 自写 sparse 展开：[fsops.py](../../src/mio_cli/fsops.py) 的 `to_raw`

## 约束与坑

1. **不能直接调用引擎里会删源的函数**，即使它们"看起来更方便"。
2. **`--merge` 只放宽"输出目录非空"这一条**，不放宽其他越界规则。
3. **`--clean-cache` 必须先释放锁**，否则护栏的"锁存活则跳过"逻辑会让清理静默失效。
4. **删除缓存条目时不要绕过 `guard_delete`**，哪怕是在 `cache gc` 内部。

## 已知限制

- `fsops.merge_segments`（[fsops.py](../../src/mio_cli/fsops.py)）当前无调用点，是 `new.dat.N` 分卷合并的预留实现。
- `env.set_tempdir`（[env.py](../../src/mio_cli/env.py)）无调用点——虽然模块文档串声明"tempfile.tempdir 必须重定向到缓存盘"，但运行期尚未接线。

## 延伸阅读

- 缓存如何被安全回收：[cache-system.md](cache-system.md)
- 引擎为什么会删源、CLI 如何隔离：[engine-integration.md](engine-integration.md)
