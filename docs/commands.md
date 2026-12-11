# mio-cli 指令手册

MIO-KITCHEN 的非破坏性 CLI 解压包工具，只提供 **unpack** 与 **pack**：无 GUI、无 Qt 依赖、不删除用户文件。

- 想了解设计原理 → [架构文档](arch/README.md)
- 想了解三区模型与安全边界 → [safety-model.md](arch/safety-model.md)

## 目录

- [总览](#总览)
- [全局选项](#全局选项)
- [语言](#语言)
- [unpack](#unpack)
- [pack](#pack)
- [list](#list)
- [info](#info)
- [check](#check)
- [cache](#cache)
- [退出码](#退出码)
- [典型工作流](#典型工作流)
- [环境要求](#环境要求)

## 总览

```text
mio-cli <command> [options]
```

| 命令 | 作用 | 是否写盘 |
| --- | --- | --- |
| `unpack` | 解包 ROM 包或镜像 | 写 OUTPUT（产物）与 CACHE |
| `pack` | 将解包项目重新打包 | 写 OUTPUT（产物）与 CACHE |
| `list` | 列出项目的可解/可打包分区 | 只读 |
| `info` | 查看单个文件的类型与内部信息 | 只读（sparse 会临时转 raw 到 `.mio-info-tmp`，用完即删） |
| `check` | 检查运行环境与外部二进制 | 只读 |
| `cache` | 缓存管理（list / info / path / clean / gc） | 仅 `clean` / `gc` 会删缓存 |

## 全局选项

| 选项 | 说明 |
| --- | --- |
| `--version` | 打印版本与构建模式，如 `mio-cli <version> (release)` |
| `-lang`, `--lang LANG` | 输出语言：`en` 或 `zh-CN`（默认按系统 locale，识别不出时用 `en`） |
| `--json` | 结构化输出：日志全部走 stderr，stdout 只输出单个 JSON 对象 |
| `--log-file FILE` | 同时把日志写入文件（追加模式，带时间戳） |
| `-q`, `--quiet` | 静默模式：只保留警告与错误 |
| `-v`, `--verbose` | 详细模式（默认） |

> `--json` 契约：开启后引擎内部的所有 `print` 都被重定向到 stderr，stdout 只剩一个 JSON 对象，便于管道与脚本解析。

## 语言

`-lang` 可以放在子命令之前或之后，两处等价。取值只接受 `en` 与 `zh-CN`，其他值直接以退出码 2 拒绝并列出可用语言。

不带 `-lang` 时按以下顺序检测，命中即停：

1. 环境变量 `LANGUAGE` / `LC_ALL` / `LC_MESSAGES` / `LANG`（`LANGUAGE` 形如 `zh_CN:en` 时取第一项）
2. Windows 用户默认 UI 语言
3. Python 的 `locale` 设置
4. 以上全部失败 → `en`

locale 标签会先归一化（小写、`_` 转 `-`、去掉 `.UTF-8` 与 `@modifier`），再查路由表。`zh-TW` / `zh-HK` 等繁体标签当前落到 `zh-CN`——同语种优先于回落英文。

文案全部位于 `src/lang/<语言码>.json`，主程序不内嵌任何语言。其中 `zh-CN.json` 是基准文件，其他语言都是它的翻译。`--help`、子命令帮助、运行日志、错误信息、`list` / `info` / `check` 的表格列头都随语言切换；`--json` 输出里的字段名不翻译。

## unpack

解包 ROM 包或镜像。输入文件全程只读，中间产物写入缓存，最终产物经原子释放写入输出目录。

```text
mio-cli unpack <input> [-o DIR] [options]
```

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `input` | 路径 | 必填 | ROM 包或镜像路径 |
| `-o`, `--output` | 目录 | `./<输入基名>` | 释放目录 |
| `--format` | 枚举 | 自动探测 | 指定源格式：`img` / `new.dat.br` / `new.dat.xz` / `new.dat` / `zst` / `payload` / `super` / `update.app` |
| `--partitions` | 列表 | 全部 | 只解指定分区，逗号分隔，如 `boot,vendor_boot` |
| `--all` | 开关 | 关 | 解包后继续解分区 |
| `--list` | 开关 | 关 | 只列出可解分区，不解包（单镜像直接列内部分区） |
| `--patch-vbmeta` | 开关 | 关 | 生成去 AVB 的 vbmeta 副本（默认完全不碰 vbmeta） |
| `--merge` | 开关 | 关 | 允许写入非空释放目录 |
| `--overwrite` | 开关 | 关 | 允许覆盖同名产物 |
| `--dry-run` | 开关 | 关 | 仅审查并打印计划，不写盘（与 `--clean-cache` 互斥） |
| `--verify-input` | 开关 | 关 | 结束后校验输入 hash 未变 |
| `--jobs` | 整数 | 自动 | payload 并行线程数 |

缓存控制（`unpack` / `pack` 通用）：

| 参数 | 说明 |
| --- | --- |
| `--cache DIR` | 缓存根目录（默认：输入所在目录 `.tmp`） |
| `--keep-cache` | 保留缓存（默认行为） |
| `--clean-cache` | 结束时清理本任务缓存 |
| `--resume` / `--no-resume` | 续跑（默认）/ 忽略已有缓存重做 |
| `--min-free GB` | 最小保留磁盘空间（GB） |

示例：

```bash
# 解 boot.img，产物释放到 ./boot
mio-cli unpack boot.img

# 解 sparse super.img，只解 system_a 与 vendor_a
mio-cli unpack super.img --partitions system_a,vendor_a -o out/super

# 先预览计划，不写盘
mio-cli unpack super.img.zst -o out/super --dry-run

# 结构化输出，便于脚本消费
mio-cli unpack boot.img --json > result.json
```

注意事项：

- 释放目录已存在且非空时会被拒绝（返回码 2，未写任何文件），需显式加 `--merge`。
- vbmeta 默认跳过（`skipped`，不算失败）。
- `--dry-run` 不会创建任何目录。
- `--list` 对单个镜像文件（super / payload）会直接列出其内部分区；传入目录时按目录列举。项目级分区表请用 `mio-cli list <project_dir>`（见下节）。
- `--keep-cache` 只是显式声明默认行为（默认即保留），无额外代码路径。

## pack

将解包项目重新打包。所有构建产物先落缓存，成功后原子释放到输出目录。

> 解包产物按原版 MIO-KITCHEN GUI 的约定生成，两边项目可互相打开：super 元数据双写（`config/super_info` 与 `parts_info` 的 `super_info` 键），A/B 槽镜像去掉 `_a` 后缀、空 B 槽不保留占位。

```text
mio-cli pack <project_dir> [-o DIR] [options]
```

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `project_dir` | 路径 | 必填 | 解包项目目录（需含 `config/parts_info`） |
| `-o`, `--output` | 目录 | `<项目>/Output` | 释放目录 |
| `--source-dir` | 目录 | 无 | 原始镜像目录（boot / logo / vbmeta 打包所需） |
| `--partitions` | 列表 | 自动推断 | 只打包指定分区 |
| `--format` | 枚举 | `raw` | 输出格式：`raw` / `sparse` / `br` / `dat` |
| `--ext4-packer` | 枚举 | `mke2fs+e2fsdroid` | ext4 打包方式：`make_ext4fs` / `mke2fs+e2fsdroid` |
| `--ext4-size` | 枚举 | `auto` | ext4 大小策略：`auto` / `origin` |
| `--erofs-compress` | 枚举 | `lz4hc` | erofs 压缩算法：`lz4` / `lz4hc` / `lzma` / `deflate` / `zstd` |
| `--erofs-level` | 0-20 | `8` | erofs 压缩等级 |
| `--erofs-legacy-kernel` | 开关 | 关 | 兼容旧内核 |
| `--erofs-uuid` | 字符串 | `auto` | erofs 分区 UUID：`auto`（读 `config/<name>_fs_options`）/ `random` / 具体 UUID |
| `--mount-point` | 字符串 | `auto` | erofs 挂载点：`auto`（读 fs_options）/ `name`（分区全名）/ 显式 `/PATH` |
| `--f2fs-readonly` | 开关 | 关 | f2fs 只读 |
| `--f2fs-compress` | 开关 | 关 | f2fs 压缩 |
| `--fs-from` | 枚举 | 无 | 文件系统转换源：`ext` / `f2fs` / `erofs` |
| `--fs-to` | 枚举 | 无 | 文件系统转换目标：`ext` / `f2fs` / `erofs` |
| `--patch-vbmeta` | 开关 | 关 | 处理 vbmeta 去 AVB |
| `--utc` | 整数 | `auto` | 时间戳（unix 秒）；`auto` 时读 fs_options，兜底当前时间。`--utc 0` 合法 |
| `--brotli-level` | 0-11 | `0` | brotli 压缩等级 |
| `--overwrite` | 开关 | 关 | 允许覆盖同名产物 |
| `--dry-run` | 开关 | 关 | 仅打印计划，不写盘 |
| `--jobs` | 整数 | 自动 | 并行线程数 |

super 动态分区参数（仅当打包 `super` 时生效）：

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `--super-type` | 枚举 | 自动推断 | 布局：`single` / `ab` / `virtual-ab` |
| `--super-group` | 字符串 | 沿用元数据 | super 主 group 名 |
| `--super-size` | 整数（字节） | 沿用元数据 | super 设备大小 |
| `--super-sparse` | 开关 | 关 | 输出 sparse super.img |
| `--super-device` | 字符串 | `super` | super 块设备名 |
| `--force-super-info` | 开关 | 关 | 跳过 `config/super_info` 与源 `super.img` 的一致性校验 |

> 未传入的 super 参数会自动处理，数据来源优先级为：**CLI 参数 > 解包时保存的 `config/super_info` > 源 super.img 现场读取**。现场读取成功后会把元数据回写到 `config/super_info` 供下次复用。

super 重建的安全约束：

- **A 槽分区缺镜像即失败**：仅 `_b` 槽允许 0 字节占位；`_a` 槽或无槽后缀分区找不到镜像时直接报错并以失败退出（退出码 1），不会产出「能刷入但开不了机」的 super。
- **产出后自检**：重建完成会读回产物元数据，断言「有镜像的分区非空、空槽为 0」，不一致即失败。
- **元数据来源校验**：`config/super_info` 记录了来源镜像（`_source`），重建时与项目内源 `super.img` 比对 `metadata_slot_count` 与各分区 `size`；不一致会拒绝重建并提示重新 unpack（或加 `--force-super-info` 强制沿用）。旧格式（无 `_source`）只 WARN 不阻断。
- **`--dry-run` 先于空间检查**：预演始终打印计划，空间不足只降级为警告。
- **空间估算按所选分区**：`--partitions odm` 只按 odm 目录估算，不按整个项目目录计算。

erofs 回打参数来源优先级（逐项独立解析）：

| 参数 | 优先级（高 → 低） | 兜底 |
| --- | --- | --- |
| UUID | `--erofs-uuid <具体值>` → `--erofs-uuid random`（生成 uuid4） → `config/<name>_fs_options` 的 `-U` 值 | 不传 `-U`，由 mkfs.erofs 用默认值 |
| 挂载点 | `--mount-point /PATH`（显式路径） → `--mount-point name`（`/<分区全名>`） → `config/<name>_fs_options` 的 `--mount-point` | `/<剥去 _a/_b 后缀的分区名>` |
| 时间戳 | `--utc <秒>` → `config/<name>_fs_options` 的 `-T` 值 | 当前时间 |

`extract.erofs -x` 解包时会自动导出 `config/<name>_fs_options`，其中记录了原包的 UUID、时间戳、挂载点与压缩参数。默认策略是**读原值回灌**，因此同一配置重复打包可得到一致的 UUID 与时间戳。

`--mount-point` 传显式路径时会打印 WARN：若该路径与 `config/<name>_file_contexts` 里的前缀不一致，SELinux 标签会错位。这属于系统层改动，需自行评估。

`--dry-run` 会为每个 erofs 分区打印实际将使用的参数与来源，例如：

```text
[DRY]   mi_ext_a: uuid=0d0c0fe4-...(fs_options) mount=/mi_ext_a(fs_options) utc=0(fs_options)
```

来源标注为 `cli` / `fs_options` / `random` / `default`。

打包结束后会打印自检对照表（`--json` 下写入 `compare` 字段）：

```text
分区              类型                 原尺寸           新尺寸        偏差  UUID
mi_ext_a        erofs           147456        126976    -13.9%  0d0c0fe4-06e5-4dfb-b3d3-195cb0ee7736
super           super       9126805504    9126805504     +0.0%  —
```

「偏差」仅在**新尺寸比原尺寸大 10% 以上**时标记 `!`（有塞不进 super 的风险）；变小属压缩率差异，正常。原尺寸优先取 `super_info` 的 `partition_table`，取不到时回退 `config/<name>_size.txt`。

示例：

```bash
# 只重打 boot，原始镜像从 rom 目录取
mio-cli pack out/boot --partitions boot --source-dir rom

# 打包所有分区并重建 super（raw）
mio-cli pack out/super

# 重建 sparse super，指定布局与设备名
mio-cli pack out/super --super-sparse --super-type ab --super-device super

# erofs 用 lzma 最高等级
mio-cli pack out/super --partitions system --erofs-compress lzma --erofs-level 20
```

注意事项：

- `super` 总是最后执行，因为它依赖其他分区的打包产物。
- 未显式指定 `--partitions` 时，会自动选择有解包目录的分区；若存在 super 元数据或源 super.img，会自动追加 `super`。
- 打包 `boot` / `logo` / `vbmeta` 需要原始镜像，用 `--source-dir` 指定。
- `--jobs` 当前仅对 `unpack` 的 payload 解包生效；`pack` 接受该参数但尚未并行化。
- mkfs.erofs 失败时会清理 `CACHE/work/<name>.img` 残留的残片；若失败原因是 fs_config 缺条目，日志会归纳为「配置缺少条目 X 等 N 个；请使用本包解包导出的 config」。

## list

列出解包项目的分区表，只读。

```text
mio-cli list <project_dir> [--mode unpack|repack] [--format FMT]
```

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `project_dir` | 必填 | 解包项目目录 |
| `--mode` | `unpack` | `unpack`（可解分区）/ `repack`（可打包分区） |
| `--format` | 自动探测 | 源格式 |

```bash
mio-cli list out/super --mode repack
```

## info

查看单个文件的类型与内部信息（分区表、ext4 卷信息、dtbo 条目等），只读。

```text
mio-cli info <file>
```

```bash
mio-cli info boot.img
mio-cli info super.img
```

> 对 sparse 输入会先临时转 raw 到同级 `.mio-info-tmp/`，解析完立即删除，不会残留大文件。

## check

检查运行环境与外部二进制是否就绪。

```text
mio-cli check
```

输出平台、二进制目录、缺失项。存在缺失时返回码为 1。

## cache

缓存管理。

```text
mio-cli cache <action> [options]
```

| 动作 | 说明 |
| --- | --- |
| `list` | 列出缓存条目；`--sort size\|time`（默认 `time`） |
| `info <task_key>` | 查看指定条目详情 |
| `path` | 打印缓存根路径 |
| `clean` | 清理缓存条目；`--all`（默认）/ `--taskKey K` / `--yes` |
| `gc` | 按 TTL 与配额回收；`--ttl-days N` / `--quota-gb N` / `--yes` |

```bash
mio-cli cache path
mio-cli cache list --sort size
mio-cli cache clean --all --yes
mio-cli cache gc --ttl-days 7 --quota-gb 20
```

> 删除受三重护栏保护：只删位于缓存根内、`manifest.owner == "mio-cli"`、且已在索引登记的条目。详见 [safety-model.md](arch/safety-model.md)。

## 退出码

| 码 | 含义 |
| --- | --- |
| `0` | 成功（含按策略跳过，如 vbmeta 默认不改、产物已存在跳过） |
| `1` | 存在错误 |
| `2` | 参数错误或审查未通过（**未写入任何文件**） |

## 典型工作流

### 改 boot 并回包

```bash
# 1. 解包
mio-cli unpack rom/boot.img -o work/boot

# 2. 修改 work/boot/ramdisk/ 下的内容

# 3. 回包（原始镜像从 rom 取）
mio-cli pack work/boot --partitions boot --source-dir rom -o work/out
```

### 改 super 内分区并重建 super

```bash
# 1. 解 super（会保存 config/super_info）
mio-cli unpack rom/super.img -o work/super

# 2. 解出想改的分区（erofs/ext4）
mio-cli unpack work/super/system_a.img -o work/system_a

# 3. 修改后重新打包该分区
mio-cli pack work/system_a --partitions system --source-dir work/super -o work/super

# 4. 重建 super（自动读取 super_info，输出 raw）
mio-cli pack work/super --super-type ab

# 需要 sparse 时
mio-cli pack work/super --super-type ab --super-sparse
```

### 转换输出格式

```bash
# 打包为 sparse
mio-cli pack work/boot --partitions boot --format sparse --source-dir rom

# 打包为 brotli 压缩的 .new.dat.br
mio-cli pack work/system --partitions system --format br
```

## 环境要求

- Windows x64（当前发布目标）
- Python 3.10 及以上（需自行安装）

安装依赖：

```bash
python -m pip install -r requirements.txt
```

环境变量：

| 变量 | 作用 |
| --- | --- |
| `MIO_PYTHON` | 指定 Python 解释器路径（发行包启动器优先使用） |
| `MIO_SOURCE_PATH` | 指定 MIO-KITCHEN 引擎源码路径（源码树运行时覆盖默认相对路径） |
| `MIO_CACHE_DIR` | 指定缓存根目录（优先于配置文件 `cacheDir`） |

配置文件 `mio-cli.json` 字段说明：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `cacheDir` | `null` | 缓存根目录，`null` 表示用默认 `<输入目录>/.tmp` |
| `cacheQuotaGB` | `20` | 缓存总配额（GB） |
| `cacheTTLDays` | `7` | 缓存保留天数 |
| `minFreeGB` | `2` | 磁盘最小保留（GB），低于则拒绝解包/打包 |
| `cpioImpl` | `Python` | ramdisk 处理实现：`Python` / `busybox` |
| `selinuxPatch` | `false` | 是否补 SELinux 上下文 |
| `projectStructure` | `Single` | 项目布局：`Single` / `Split` |
| `jobs` | `0` | 并行线程数，`0` 表示自动 |
