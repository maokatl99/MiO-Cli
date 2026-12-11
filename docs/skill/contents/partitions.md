# 分区参考

> **本文的分区清单来自文档示例，不是穷举。** 实际项目请用 `mio-cli list <project_dir>`（`--mode unpack|repack`）与 `mio-cli info <file>` 现查；文档没写到的格式不要假设支持。

**本文覆盖**：可识别的输入格式、镜像类型分发、分区与打包器对应、super 布局约束、槽位命名、erofs 配置产物。
**什么时候读**：判断某个分区/格式能否处理、该选哪个参数时。

## 1. 可识别的输入格式

来源：`unpack --format` 枚举 + `info` 可识别的类型。

| 格式 | 说明 | 怎么处理 |
| --- | --- | --- |
| `img` | 普通镜像 | `unpack` 自动探测；`info` 查看内部信息 |
| `new.dat` | dat 格式镜像 | `unpack` 直接解包 |
| `new.dat.br` | brotli 压缩的 `.new.dat` | `unpack` 解压后解包 |
| `new.dat.xz` | xz 压缩的 `.new.dat` | `unpack` 解压后解包 |
| `zst` | zstd 压缩镜像 | `unpack` 解压（解压件落缓存 `tmp/`）后处理 |
| `payload` | payload 格式（完整 OTA 的分区数据） | `unpack` 并行解出各分区（`--jobs` 生效） |
| `super` | Android 动态分区镜像 | `unpack` 列出并解出子分区 |
| `update.app` | 容器类型（与 super / payload 同组处理） | `unpack` 解到 `work/` 根后收集子分区 |

容器解包还包含 ozip / kdz / ofp / ops 等分支，但具体支持范围请以 `mio-cli info` / `unpack` 实际行为为准，不要凭本文列举。

## 2. 镜像类型与处理方式

来源：`docs/arch/data-flow.md` 的镜像类型分发决策树。分发顺序固定，不能调换：

| 顺序 | 判定 | 处理 |
| --- | --- | --- |
| 1 | `gettype` 返回 `fnf` / `fne` / `unknown` | 跳过，记为 `skipped` |
| 2 | sparse | 先 `to_raw` 转 raw 到缓存 `tmp/`，再**重新判型** |
| 3 | 转 raw 后仍未知 | 直接把 raw 释放到 OUTPUT |
| 4 | vbmeta | 默认**完全不碰**（`skipped`）；加 `--patch-vbmeta` 才生成去 AVB 副本 |
| 5 | super / payload / update.app | 解到 `work/` 根，再收集子分区 |
| 6 | 命中镜像 handler | 交给对应 handler 解到 `work/<name>` |
| 7 | 都不命中 | 不支持，记为 `skipped` |

两个关键点：

- **sparse 必须先转 raw 再重判型**：sparse 只是打包方式，真实类型可能是 super、ext4、dtbo……不展开就判不出来。
- **vbmeta 排在 super 之前**：默认完全不碰是"非破坏性"的直接体现。

文档记录的规模：**14 个镜像 handler + 11 种容器解包器**。具体清单请用 `mio-cli list` / `info` 确认，不要凭记忆列举。

## 3. 分区与打包器对应

来源：`pack` 主流程与参数表。

| 分区类别 | 示例 | 打包所需 | 相关参数 |
| --- | --- | --- | --- |
| boot 类 | `boot`、`vendor_boot`、`init_boot` | 需 `--source-dir` 提供原始镜像 | — |
| logo 类 | `logo` | 需 `--source-dir` | — |
| vbmeta | `vbmeta` | 需 `--source-dir`；默认不改 | `--patch-vbmeta` |
| dtbo | `dtbo` | 不需要 `--source-dir` | — |
| ext4 文件系统 | `system`、`system_a` 等 | 目录内容 + 打包器 | `--ext4-packer`（`make_ext4fs` / `mke2fs+e2fsdroid`）、`--ext4-size`（`auto` / `origin`） |
| erofs 文件系统 | 同上 | 目录内容 + 压缩配置 | `--erofs-compress`（`lz4` / `lz4hc` / `lzma` / `deflate` / `zstd`）、`--erofs-level`（0-20）、`--erofs-legacy-kernel`、`--erofs-uuid`、`--mount-point` |
| f2fs 文件系统 | 同上 | 目录内容 | `--f2fs-readonly`、`--f2fs-compress` |
| super | `super` | 其他分区产物 + `config/super_info` | `--super-type`、`--super-group`、`--super-size`、`--super-sparse`、`--super-device`、`--force-super-info` |

关于 `--fs-from` / `--fs-to`（`ext` / `f2fs` / `erofs`）：文档明确它**只改分派用的类型，不做真正的数据迁移**。不要假设它会转换内容。

## 4. super 布局与约束

来源：`docs/arch/data-flow.md` 的 super 组装流程与 `pack --super-*` 参数。

布局判定：

| 条件 | 判定为 |
| --- | --- |
| B 槽有镜像 | `ab` |
| B 槽为空 | `virtual-ab` |
| 无槽后缀 | `single` |

硬性约束（来自 liblp，不满足 lpmake 直接失败）：

- 块设备大小必须是 **4096 的整数倍**。
- 分区起始必须 **1MiB 对齐**。
- 元数据区预留 **1MiB**。
- 最小尺寸 = 1MiB 元数据 + Σ（每镜像 1MiB 对齐），与 `super_info` 的 `info_size` / `--super-size` 取最大值。
- **无镜像的分区声明为 0 大小占位**，对应 A/B 布局的空 B 槽；绝不能拿 A 槽镜像冒充 B 槽。仅 `_b` 槽允许 0 占位，`_a` 槽或无槽后缀分区缺镜像即失败。

其他要点：

- 主 group 名：`--super-group` 优先，否则取首个非 `default` group 去槽后缀。
- `--super-sparse` 决定输出 sparse；super 的格式由 lpmake 决定，不走 `--format` 转换。
- `super` **总是最后执行**，因为它依赖其他分区的打包产物。
- 元数据来源优先级：CLI 参数 > `config/super_info` > 源 `super.img` 现场读取；现场读取成功会回写 `config/super_info`。
- `config/super_info` 的 `_source` 会与源 `super.img` 比对 `metadata_slot_count` 与分区 `size`，不一致拒绝重建（`--force-super-info` 可强制沿用）。

## 5. 槽位命名

- A/B 布局下分区名带 `_a` / `_b` 后缀，如 `system_a`、`vendor_a`。
- `single` 布局下合并 `_a` / `_b` 为单一分区。
- `ab` 布局保留原名。
- `--partitions` 用逗号分隔，例如：

```bash
mio-cli unpack super.img --partitions system_a,vendor_a -o out/super
```

- 解包产物**去槽后缀**：`mi_ext_a.img` → `mi_ext.img`，0 字节的 `mi_ext_b.img` 不保留。因此 `config/<name>_*` 文件名也是去后缀的。
- 但按原分区名过滤仍然有效：`--partitions mi_ext_a` 与 `--partitions mi_ext` 都能命中。

## 6. erofs 回打依赖的配置产物

`extract.erofs -x` 解包时导出四个配置产物，`<name>` 为去槽后缀的分区名：

| 文件 | 内容 |
| --- | --- |
| `config/<name>_fs_options` | UUID、时间戳、挂载点、压缩参数（回打时回灌） |
| `config/<name>_fs_config` | 文件 uid/gid/mode 映射 |
| `config/<name>_file_contexts` | SELinux 标签 |
| `config/<name>_size.txt` | 原分区大小（自检对照表的兜底来源） |

`_fs_options` 缺失时 `unpack` 只 WARN 不失败，但回打会退回默认 UUID，与原厂不一致——这是最容易被忽略的"看起来成功"的坑。

## 7. 文件系统类型速查

| 类型 | 解包 | 打包 |
| --- | --- | --- |
| ext4 | 直接解出目录 | `--ext4-packer` / `--ext4-size` 控制 |
| erofs | 直接解出目录 | `--erofs-compress` / `--erofs-level` / `--erofs-legacy-kernel` / `--erofs-uuid` / `--mount-point` / `--utc` 控制 |
| f2fs | 直接解出目录 | `--f2fs-readonly` / `--f2fs-compress` 控制 |

> `--fs-from` / `--fs-to` 只影响分派类型，不做数据迁移。

## 8. 两个必须记住的坑

1. **`_b` 槽 size 不可信**：引擎 `lpunpack.get_size()` 用 partitions 下标索引 extents 表，两表条目数不等，导致 `partition_table[].size` 对 `_b` 槽返回别的分区的尺寸。依赖原尺寸时必须用 `partition_layout` 判空槽（详见项目仓库 `docs/arch/engine-integration.md`）。
2. **`_fs_options` 可能缺失**：`extract.erofs -x` 未导出时只 WARN；回打该分区退回默认 UUID，与原厂不一致但不报错。

## 相关文档

完整参数与设计说明在项目仓库的 `docs/commands.md` 与 `docs/arch/`（不随发行包分发）。
