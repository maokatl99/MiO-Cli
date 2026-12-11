# 工作流

**本文覆盖**：从"要做一件事"到"拿到产物并校验"的步骤，含失败排查。
**什么时候读**：知道目标，但不确定命令顺序、参数组合或产物位置时。

每条工作流统一格式：**前提 → 命令 → 预期产物 → 校验**。

## W1 改 boot 并回包

**前提**：有一个 `rom/boot.img`，想改 ramdisk 里的内容后回包。

```bash
# 1. 解包
mio-cli unpack rom/boot.img -o work/boot

# 2. 修改 work/boot/ramdisk/ 下的内容

# 3. 回包（原始镜像从 rom 取）
mio-cli pack work/boot --partitions boot --source-dir rom -o work/out
```

**预期产物**：`work/boot/`（解包目录，含 ramdisk 等）；`work/out/` 下新的 boot 镜像。

**校验**：`mio-cli info work/out/boot.img` 能看到正常的分区/头部信息；退出码 0。

> 必须带 `--source-dir rom`：打包 boot 需要原始镜像里的信息，缺失会失败。

## W2 改 super 内分区并重建 super

**前提**：有一个 `rom/super.img`（可能是 sparse），想改其中某个文件系统分区后重建 super。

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

**预期产物**：`work/super/config/super_info`（元数据）；`work/super/` 下重建的 super 镜像。

**校验**：`mio-cli list work/super --mode repack` 确认分区都被识别；`mio-cli info <新super.img>` 能看到全部分区表。

要点：

- 第 4 步会自动读 `config/super_info`，无需重复传 `--super-size` / `--super-group`。
- `super` 总是最后执行，因为它依赖其他分区的打包产物。
- raw 与 sparse 由 `--super-sparse` 决定，不靠 `--format`。
- 若 `config/super_info` 与项目内源 `super.img` 的 `metadata_slot_count` / 分区 `size` 不一致，会拒绝重建；此时重新 unpack，或确认无误后加 `--force-super-info`。
- 只改某个分区时，用 `--partitions` 缩小范围，空间估算也只按所选分区计算。

## W3 转换输出格式

**前提**：已有解包项目，想换产物格式。

```bash
# 打包为 sparse
mio-cli pack work/boot --partitions boot --format sparse --source-dir rom

# 打包为 brotli 压缩的 .new.dat.br
mio-cli pack work/system --partitions system --format br
```

**预期产物**：`pack --format` 可选 `raw` / `sparse` / `br` / `dat`，产物按所选格式落地。

**校验**：`mio-cli info <产物>` 能识别出新格式；退出码 0。

> `--brotli-level`（0-11，默认 0）只影响 `br` 输出的压缩等级。`super` 的 raw/sparse 由 `--super-sparse` 决定，不走 `--format`。

## W4 先预演再执行

**前提**：不确定命令会往哪里写、会不会覆盖，想先看计划。

```bash
mio-cli unpack super.img.zst -o out/super --dry-run
mio-cli pack work/super --super-type ab --dry-run
```

**预期产物**：无（`--dry-run` 不创建任何目录、不写盘）。打包预演还会逐分区打印 erofs 实际将使用的 UUID / 挂载点 / 时间戳及其来源。

**校验**：stdout/stderr 打印的计划与预期一致后，去掉 `--dry-run` 正式执行。

配套：

- `--verify-input`：结束后校验输入 hash 未变，用于确认输入确实没被动过。
- `--dry-run` 与 `--clean-cache` 互斥。
- 打包时 `--dry-run` 先于空间检查，空间不足只降级为警告。

## W5 只读探查（开工前）

**前提**：刚拿到一个 ROM 包/镜像，想先搞清楚环境与内容。

```bash
# 1. 环境与外部二进制是否齐全（缺失时退出码 1）
mio-cli check

# 2. 项目的可打包分区
mio-cli list work/super --mode repack

# 3. 单个文件的类型与内部信息
mio-cli info super.img
mio-cli info boot.img

# 4. 只看某个镜像内部有哪些分区，不写盘
mio-cli unpack super.img --list
```

**预期产物**：无写盘。`info` 对 sparse 会临时转 raw 到 `.mio-info-tmp/`，解析完立即删除。

**校验**：`check` 退出码 0；`list` 输出的分区与预期一致。

> 解包后想知道"还能解哪些分区"，用 `mio-cli list <project_dir>`（默认 `--mode unpack`），不要指望 `unpack --all`。

## W6 脚本化调用

**前提**：要把 mio-cli 接进脚本/CI。

```bash
mio-cli unpack boot.img --json > result.json
mio-cli unpack boot.img --json --log-file logs/unpack.log
mio-cli pack work/super --json --super-type ab > pack.json
```

**预期产物**：stdout 单个 JSON 对象；日志全部在 stderr，并同时追加到 `--log-file` 指定文件。

**校验**：按退出码分支——`0` 成功、`1` 有错误、`2` 参数/审查未通过（未写任何文件）。打包结果的 `compare` 字段含每分区原尺寸/新尺寸/偏差/UUID。

要点：

- `--json` 下不要从 stdout 读日志，日志只在 stderr。
- `-q` 只保留警告与错误；`-v` 是默认详细模式。
- JSON 字段名不随 `-lang` 翻译。

## W7 缓存管理

**前提**：缓存占用变大，或想确认缓存位置。

```bash
mio-cli cache path                      # 打印缓存根
mio-cli cache list --sort size          # 按大小列出条目
mio-cli cache info <task_key>           # 查看单条详情
mio-cli cache clean --all --yes         # 清理全部条目
mio-cli cache gc --ttl-days 7 --quota-gb 20
```

**预期产物**：`clean` / `gc` 会删除符合条件的缓存条目；其余只读。

**校验**：`cache list` 确认条目变化；退出码 0。

要点：

- 删除受三重护栏保护：位于缓存根内 + `manifest.owner == "mio-cli"` + 索引已登记，三者同时满足才删。
- `cache clean` 支持 `--all`（默认）/ `--taskKey K` / `--yes`；`cache gc` 支持 `--ttl-days N` / `--quota-gb N` / `--yes`。
- 条目 taskKey 形如 `<stem>-<fp8>`（如 `boot-3f8a2c1d`）。
- 缓存根优先级：`--cache` > `MIO_CACHE_DIR` > 配置 `cacheDir` > `<输入目录>/.tmp`。

## W8 失败排查

**退出码 2（未写任何文件）常见成因**：

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 解包被拒绝 | 释放目录已存在且非空 | 加 `--merge`，或换一个空目录 |
| 解包/打包被拒绝 | `cache` 与 `output` 互相嵌套 | 把缓存与输出放到互不包含的目录（缓存目录名为 `.tmp` 时例外） |
| 解包被拒绝 | 输入位于输出目录内，或缓存等于输入 | 调整 `-o` / `--cache` |
| 打包被拒绝 | 项目目录缺 `config/parts_info` | 确认 `project_dir` 是真正的解包项目目录 |
| 打包被拒绝 | 磁盘剩余低于 `minFreeGB`（默认 2GB） | 清理磁盘或调小 `--min-free` |
| 打包被拒绝 | `config/super_info` 与源 `super.img` 不一致 | 重新 unpack，或确认后加 `--force-super-info` |

**其他常见情况**：

- **vbmeta 没产物**：默认跳过（`skipped`），不算失败，退出码仍为 0；需要去 AVB 时加 `--patch-vbmeta`。
- **产物已存在**：默认跳过（`skipped`），不算失败；需要覆盖时加 `--overwrite`。
- **A 槽分区缺镜像**：重建 super 直接失败（退出码 1）。仅 `_b` 槽允许 0 字节占位，不能拿 A 槽镜像冒充 B 槽。
- **`pack` 漏了 super**：`super` 必须最后执行；未指定 `--partitions` 时，若存在 super 元数据或源 `super.img` 会自动追加 `super`。
- **`boot` / `logo` / `vbmeta` 打包失败**：检查是否漏了 `--source-dir`。
- **erofs 回打后 UUID 变了**：检查 `config/<name>_fs_options` 是否存在（缺失时只 WARN，回打退回默认 UUID）；或用 `--dry-run` 看参数来源是否标为 `fs_options`。
- **mkfs.erofs 失败提示"配置缺少条目"**：用本包解包导出的 `config/`，不要混用其他项目的 config。
- **f2fs 相关打包失败**：`check` 不校验 f2fs 相关二进制，可能实际缺失，需自行确认引擎 `bin` 目录。
- **日志里混入 `[Lpunpack] Cannot get info of this super image`**：引擎 `finally` 里的无条件 print，属已知噪声，不代表失败。

## 相关文档

完整参数与设计说明在项目仓库的 `docs/commands.md` 与 `docs/arch/`（不随发行包分发）。
