# 缓存系统

**这篇解决什么问题**：缓存如何寻址、如何支持续跑、如何被安全回收？为什么目录和文件用不同的指纹方式？

## 设计目标

- **可复用**：同一输入重复执行时命中同一缓存目录，不重复解包。
- **可续跑**：中断后再次运行能跳过已完成的步骤。
- **可安全删除**：只删本工具创建、已登记、位于缓存根内的条目。

## 指纹寻址

每个任务有唯一的 `taskKey`，形式为 `<sanitized_stem>-<fp8>`：

```text
boot.img          →  boot-3f8a2c1d
super.img         →  super-b7407329
/out/super（目录） →  super-9c4e17ab
```

`fp8` 是 8 位十六进制指纹。关键决策在于**文件和目录的指纹算法不同**：

| 对象 | 指纹输入 | 原因 |
| --- | --- | --- |
| **文件** | `sha256(abspath \| size \| mtime_ns)[:8]` | 输入一变（内容/时间）即失效，符合"输入只读、按内容寻址"语义 |
| **目录** | `sha256(abspath \| "dir")[:8]` | 目录 mtime 会随任何写入变化；若纳入指纹，则每次打包都产生新 taskKey，缓存无限堆积且永不命中 |

打包的输入是项目目录。目录指纹若包含 mtime，打包产物写回项目目录后 mtime 即变化，下次必然 miss，因此目录只取 `abspath|dir`。实现见 [cache.py](../../src/mio_cli/cache.py)。

## 缓存根解析（5 级优先级）

```mermaid
flowchart TD
    a["resolve_cache_root(cli_arg, default_parent)"]
    q1{"--cache 指定?"}
    q2{"MIO_CACHE_DIR 环境变量?"}
    q3{"config.cacheDir 配置?"}
    d4["default_parent / .tmp"]
    q5["写入探针 .mio-write-test"]
    ok["返回候选目录"]
    fallback["回退到系统缓存目录<br/>Win: LOCALAPPDATA/mio-cli/cache<br/>POSIX: XDG_CACHE_HOME/mio-cli"]

    a --> q1
    q1 -->|是| q5
    q1 -->|否| q2
    q2 -->|是| q5
    q2 -->|否| q3
    q3 -->|是| q5
    q3 -->|否| d4 --> q5
    q5 -->|成功| ok
    q5 -->|失败| fallback
```

相对路径一律基于 `env.ORIGINAL_CWD` 解析（因为 `bootstrap()` 已 chdir 到引擎目录，若用当前 cwd 会把缓存算到引擎目录下）。实现见 [cache.py](../../src/mio_cli/cache.py)。

## manifest 状态机

每个缓存条目的 `manifest.json` 记录阶段状态，阶段**单调前进、不回退**：

```mermaid
stateDiagram-v2
    [*] --> created
    created --> inspected: 审查通过
    inspected --> staged: 缓存目录就绪
    staged --> extracted: 中间产物完成
    extracted --> released: 产物释放完成
    released --> verified: 产物核对通过
    verified --> [*]

    staged --> interrupted: Ctrl+C
    extracted --> interrupted: Ctrl+C
    released --> interrupted: Ctrl+C
    staged --> failed: 异常
    extracted --> failed: 异常
    released --> failed: 异常

    interrupted --> staged: 再次运行续跑
    failed --> staged: 再次运行重试
```

状态机有两条性质：

1. **`stage_set` 单调**：只允许前进到更后的阶段，不能倒退（[cache.py](../../src/mio_cli/cache.py)）。这保证"已核对"的条目不会被误标为"未完成"。
2. **`interrupted` / `failed` 可恢复**：异常路径写入这两个状态，下次运行时不会命中"完成"判定，但也不会删掉已有的中间产物——由 `step_done` 逐个步骤判断是否需要重做。

## 任务锁与失效接管

```mermaid
flowchart LR
    a["lock.acquire()"]
    b{"O_CREAT|O_EXCL<br/>创建 .lock 成功?"}
    ok["获得锁"]
    stale{"is_stale()?<br/>pid 不存活 或 超时"}
    take["unlink 旧锁<br/>递归重试<br/>标记 stale_taken_over"]
    deny["获取失败"]

    a --> b
    b -->|是| ok
    b -->|否| stale
    stale -->|是| take --> a
    stale -->|否| deny
```

锁文件内容记录 `pid` / `started_at` / `argv[:8]` / `host`。判断失效的依据是 PID 是否存活（Windows 用 `OpenProcess`，POSIX 用 `os.kill(pid, 0)`），存活则拒绝、不存活则接管。实现见 [cache.py](../../src/mio_cli/cache.py)。

## 回收：TTL 与配额

- **TTL**：按条目目录 mtime，超过 `cacheTTLDays` 天未访问的删除。
- **配额**：若缓存总大小超过 `cacheQuotaGB`，按 mtime 升序（最久未用优先）逐条删除，直到配额内。

两者都走三重护栏（见 [safety-model.md](safety-model.md)），且锁存活的条目跳过。

## 代码锚点

行号不写进文档（必然失效），按「模块 → 入口」定位，全部在 [cache.py](../../src/mio_cli/cache.py)：

- 指纹与 taskKey：`fingerprint` / `task_key`
- 缓存根解析：`resolve_cache_root`
- 任务锁：`CacheLock`
- 索引：`CacheIndex`
- 条目与状态机：`CacheEntry` / `STAGE_ORDER`
- 护栏与清理：`guard_delete`
- GC：`CacheManager.gc`

## 约束与坑

1. **目录指纹绝不能包含 mtime**，否则 pack 缓存永不命中。
2. **`--clean-cache` 必须先释放锁再清理**，否则护栏判定占用中而静默跳过。
3. **`stage_set` 不允许回退**，新增阶段应追加到 `STAGE_ORDER` 末尾。
4. **索引写入用 `os.replace` 保证原子性**，不做加锁串行化。

## 已知限制

- `GLOBAL_LOCK_NAME`（[cache.py](../../src/mio_cli/cache.py)）常量已定义但无任何使用点；`CacheManager` 没有"全局锁串行化索引写入"的代码路径，`.mio-cache.json` 的并发写靠 `os.replace` 原子性而非锁。
- `CACHE/release/` 目录已声明（[cache.py](../../src/mio_cli/cache.py)）但未实际使用。
- `resume` 参数只落在签名上，实际续跑判定仅靠 `step_done("copy_input")`。

## 延伸阅读

- 三重删除护栏细节：[safety-model.md](safety-model.md)
- 缓存目录在数据流中的位置：[data-flow.md](data-flow.md)
