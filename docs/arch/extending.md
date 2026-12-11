# 扩展指南

**这篇解决什么问题**：要支持新的镜像格式、容器格式、打包器或 CLI 子命令时，具体改哪几处代码？每处的作用是什么？

> 动手前请先读 [engine-integration.md](engine-integration.md) 的 bootstrap 铁律，以及 [safety-model.md](safety-model.md) 的非破坏性原则。

## 新增一个镜像 handler

以新增 `foo` 类型镜像为例，**三处必改**：

```mermaid
flowchart TD
    a["新镜像类型 foo"]
    b["1 写 _unpack_foo(name, img, entry, report)"]
    c["2 注册 IMAGE_HANDLERS['foo'] = _unpack_foo"]
    d["3 补 VERIFY_RULES['foo']"]
    e["（可选）pack.py 增加 _pack_foo 并在 run 中分派"]

    a --> b --> c --> d --> e
```

1. **写 handler**：在 [unpack.py](../../src/mio_cli/unpack.py) 中仿照 `_unpack_boot` / `_unpack_ext4` 写一个函数，签名为 `(name, img, entry, report) -> List[Path]`。所有中间产物写 `entry.work`，返回"待释放的目录/文件 + 目标名"列表。
2. **注册**：在 [IMAGE_HANDLERS](../../src/mio_cli/unpack.py) 表中加一行 `"foo": _unpack_foo`。
3. **产物核对**：在 [VERIFY_RULES](../../src/mio_cli/unpack.py) 加一条谓词，用于第 6 阶段的产物校验。若该类型产物是单文件而非目录，可返回空让默认逻辑按 artifacts 判定。
4. **（可选）打包支持**：若要能回包，在 [pack.py](../../src/mio_cli/pack.py) 加 `_pack_foo`，并在 [PackJob.run](../../src/mio_cli/pack.py) 的分派链里加 `elif kind == "foo":`。

**注意**：handler 内所有引擎调用必须经 `env.safe_engine_call`，所有引擎导入必须在函数体内。

## 新增容器格式

容器解包走 [CONTAINER_TYPES](../../src/mio_cli/unpack.py) 与 [_extract_container](../../src/mio_cli/unpack.py)：

1. 在 `CONTAINER_TYPES` 集合里加入类型名（`gettype` 能识别出的值）。
2. 在 `_extract_container` 里加 `elif kind == "xxx":` 分支，解到 `entry.extract/<kind>/`。
3. 若该容器格式需要外部工具且可能改写源，**先 `fsops.copy_in` 到 CACHE 再调用**（参考 ozip/kdz/ofp/ops 分支）。

## 新增打包器

1. 在 [pack.py](../../src/mio_cli/pack.py) 写 `_pack_xxx(name, src_dir) -> Optional[Path]`，产物写到 `self.work`，最后经 `self._finalize_image(name, out_img, kind)` 收敛格式并释放。
2. 在 [PackJob.run](../../src/mio_cli/pack.py) 的分派链加分支。
3. 若新增外部二进制，在 [build-config.json](../../scripts/build-config.json) 的 `environment.binaries` 加入文件名，并在 [env.ensure_binaries](../../src/mio_cli/env.py) 的 `required` 列表同步（避免 `check` 漏报）。

## 新增 CLI 子命令

1. 在 [__main__.py](../../src/mio_cli/__main__.py) 的 [build_parser](../../src/mio_cli/__main__.py) 里 `sub.add_parser(...)` 并添加参数。
2. 在 [main](../../src/mio_cli/__main__.py) 的分发链里加 `if args.command == "xxx":`，延迟导入业务模块并调用。
3. 若需要缓存，复用 `_add_cache_ctl` 与 `_add_common`；若只读，`_add_common(parser, cache=False)`。

## 新增外部二进制

1. 把二进制文件放到引擎的 `bin/Windows/AMD64/`。
2. 在 [build-config.json](../../scripts/build-config.json) 的 `environment.binaries` 加入文件名——构建时会复制进产物。
3. 在 [env.ensure_binaries](../../src/mio_cli/env.py) 的 `required` 列表同步——`check` 命令会校验。

> 已知口径差异：`ensure_binaries` 当前只列 14 项，`build-config` 列 19 项（含 f2fs 相关）。新增时两边都要加。

## 新增配置项

1. 在 [config.py](../../src/mio_cli/config.py) 的 `DEFAULT_CONFIG` 加默认值。
2. 加一个 `@property` 便捷访问器。
3. 若要暴露给用户，在 [commands.md](../commands.md) 的配置字段表补充说明。

## 代码锚点

行号不写进文档（必然失效），按「模块 → 入口」定位：

- 镜像 handler 注册：[unpack.py](../../src/mio_cli/unpack.py) 的 `IMAGE_HANDLERS`
- 产物核对：[unpack.py](../../src/mio_cli/unpack.py) 的 `VERIFY_RULES`
- 容器类型：[unpack.py](../../src/mio_cli/unpack.py) 的 `CONTAINER_TYPES`
- 容器解包：[unpack.py](../../src/mio_cli/unpack.py) 的 `_extract_container`
- 打包分派：[pack.py](../../src/mio_cli/pack.py) 的 `PackJob.run`
- 子命令注册：[__main__.py](../../src/mio_cli/__main__.py) 的 `build_parser` / `main`
- 二进制校验：[env.py](../../src/mio_cli/env.py) 的 `ensure_binaries`
- 配置默认值：[config.py](../../src/mio_cli/config.py) 的 `DEFAULT_CONFIG`

## 约束与坑

1. **handler 返回的是"待释放"路径，不是直接写 OUTPUT**——释放统一走 `fsops.release`。
2. **不要在 handler 里删任何源文件**，中间件留在 CACHE 即可。
3. **新增外部二进制必须同步两处清单**（build-config 与 ensure_binaries），否则要么产物缺文件、要么 check 漏报。
4. **新增容器分支若会改写源，必须先复制到 CACHE**。

## 已知限制

- 新增 handler 后 `--all` 不会自动下钻：`run_unpack` 的 `all_parts` 形参当前只被赋值、未在流程中读取（见 [data-flow.md](data-flow.md) 的已知限制）。
- 新增打包器时 `--jobs` 不会生效：`run_pack` 的 `jobs` 形参未在函数体内使用，`PackJob` 也不接收它。
- 文件系统转换（`--fs-from` / `--fs-to`）只改分派用的 `kind`，不做真正的数据迁移，新增类型时不要假设它会转换内容。
- `super_info.partition_table[].size` 对 `_b` 槽分区不可信（引擎 `_get_info` 的 extents 下标错位），新增依赖原尺寸的逻辑必须自行用 `partition_layout` 判空槽，见 [engine-integration.md](engine-integration.md#引擎-_get_info-的-size-错位)。

## 新增分区类型时的 erofs 参数约定

新增 erofs 相关打包路径时，**UUID / 挂载点 / 时间戳一律从 `config/<name>_fs_options` 回灌**，禁止硬编码或直接取当前时间：

- 用 `project.read_fs_options(name)` 读原值（`uuid` / `utc` / `mount_point` / `compress`）
- 用 `PackJob._erofs_params(name)` 做三级优先级解析，返回值含 `*_src` 来源标注
- `--utc` 判定用 `is not None`，不能用真值判断（`--utc 0` 合法）

## 延伸阅读

- 数据流与分发优先级：[data-flow.md](data-flow.md)
- 构建产物如何组装：[build-and-release.md](build-and-release.md)
- 非破坏性约束：[safety-model.md](safety-model.md)
