---
name: mio-cli
description: mio-cli 的非破坏性解包/回包用法：unpack、pack、list、info、check、cache 的参数、工作流与分区参考。当需要解包或回包 Android ROM 包、super.img、boot.img、payload、new.dat(.br/.xz) 等镜像，或需要判断某分区/格式能否处理、该用哪个参数时使用。
---

# mio-cli 使用 skill

MIO-KITCHEN 的非破坏性 CLI 解压包工具：`unpack` 与 `pack` 两条核心能力，外加 `list` / `info` / `check` / `cache` 四个旁路命令。无 GUI、无 Qt 依赖。

## 三条硬约束（使用者视角）

1. **输入只读**：输入镜像/ROM 包全程不被写入，也不会被原地改写。
2. **中间产物只落缓存**：解包与打包的中间文件都写在 CACHE，不污染输出目录。
3. **产物原子释放**：最终产物先写临时文件 `.name.mio-part` 再 `os.replace` 落盘，不会出现半截文件。

因此它**不会删除你的文件**。唯一会删除的地方是缓存清理（`cache clean` / `cache gc` / `--clean-cache`），受三重护栏保护（位于缓存根内 + `manifest.owner == "mio-cli"` + 索引已登记）。

## 30 秒速查表

| 命令 | 作用 | 是否写盘 |
| --- | --- | --- |
| `mio-cli unpack` | 解包 ROM 包或镜像 | 写 OUTPUT（产物）与 CACHE |
| `mio-cli pack` | 将解包项目重新打包 | 写 OUTPUT（产物）与 CACHE |
| `mio-cli list` | 列出项目的可解/可打包分区 | 只读 |
| `mio-cli info` | 查看单个文件的类型与内部信息 | 只读（sparse 会临时转 raw 到 `.mio-info-tmp`，用完即删） |
| `mio-cli check` | 检查运行环境与外部二进制 | 只读 |
| `mio-cli cache` | 缓存管理（list / info / path / clean / gc） | 仅 `clean` / `gc` 会删缓存 |

退出码：`0` 成功（含按策略跳过）｜`1` 有错误｜`2` 参数或审查未通过，**未写入任何文件**。

## 该读哪个 reference

| 你的问题 | 读这个 |
| --- | --- |
| 某个参数是什么意思、默认值是什么、erofs 回打参数从哪来 | [references/commands.md](references/commands.md) |
| 我要一步步做完一件事（改 boot、重建 super、转格式、排查失败） | [references/workflows.md](references/workflows.md) |
| 这个分区/格式能不能处理、该选哪个参数、super 怎么布局 | [references/partitions.md](references/partitions.md) |

## 分流表：想做什么 → 先看哪里

| 意图 | 入口 |
| --- | --- |
| 解一个不认识的文件，先看它是什么 | `mio-cli info <file>` → 需要时 [references/partitions.md](references/partitions.md) |
| 改 ramdisk / boot 后回包 | [references/workflows.md](references/workflows.md) W1 |
| 改 super 内某个分区再重建 | [references/workflows.md](references/workflows.md) W2 |
| 换产物格式（raw / sparse / br / dat） | [references/workflows.md](references/workflows.md) W3 |
| 不想写盘先看计划 | [references/workflows.md](references/workflows.md) W4 |
| 接 CI / 解析输出 | [references/workflows.md](references/workflows.md) W6 |
| 缓存占空间 | [references/workflows.md](references/workflows.md) W7 |
| 命令报错 / 退出码 2 | [references/workflows.md](references/workflows.md) W8 |
| 想确认某个开关/参数是否存在 | [references/commands.md](references/commands.md) |

## 最容易踩的坑

1. **输出目录已存在且非空会被拒绝**（返回码 2），需要显式加 `--merge`。
2. **回包 `boot` / `logo` / `vbmeta` 必须用 `--source-dir` 指定原始镜像目录**。
3. **super 的 raw/sparse 只由 `--super-sparse` 决定**，`--format` 对它无效；且 `super` 总是最后执行。
4. **重建 super 时 A 槽分区缺镜像直接失败**（退出码 1），只有 `_b` 槽允许 0 字节占位。
5. **erofs 回打要沿用 `config/<name>_fs_options`**；该文件缺失时只 WARN，回打会退回默认 UUID 与原厂不一致。
6. **`--all` 不改变行为、`pack --jobs` 不生效**：不要指望它们。

## 相关文档

完整参数与设计说明在项目仓库的 `docs/commands.md` 与 `docs/arch/`（不随发行包分发）。
