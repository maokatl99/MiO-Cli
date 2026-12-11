---
name: 问题反馈
about: 报告 bug、功能建议或文档问题
title: "[bug] 一句话描述"
labels: ""
assignees: ""
---

> 提交前请先看 [docs/commands.md](../../docs/commands.md) 与 [docs/arch/README.md](../../docs/arch/README.md)，并用 `mio-cli --version` 确认版本。涉及解包/打包问题时，请附上 `--dry-run` 输出——它不写盘，且能完整反映工具的参数决策。

标题格式：`[类型] 一句话描述`，类型取值 `bug` / `feature` / `docs` / `question`。

例：`[bug] pack 重建 super 时 B 槽分区被塞入 A 槽镜像`

---

## 1. 环境

```text
mio-cli 版本:      （mio-cli --version 输出）
平台:              （如 Windows 11 / PowerShell 7.4）
调用方式:          （发行包 mio-cli.cmd / 源码树 python -m mio_cli）
```

`mio-cli check` 输出（缺失二进制会在这里暴露）：

```text

```

---

## 2. 复现步骤

```powershell
# 1.
# 2.
# 3.
```

若涉及镜像，请说明来源（厂商原包 / 自己重打 / 他人分享）与是否 sparse。

---

## 3. 输入与预期

| 项 | 内容 |
| --- | --- |
| 输入文件 | 名称、大小、类型（`mio-cli info <file>` 输出） |
| 分区 | 涉及哪些分区，文件系统（ext4 / erofs / f2fs） |
| 期望行为 | |
| 实际行为 | |

`mio-cli info` 输出：

```text

```

---

## 4. 命令与输出

完整命令（含全部参数）：

```powershell

```

`--dry-run` 输出（若适用）：

```text

```

实际执行的输出（**保留 `[INFO]/[WARN]/[ERROR]/[OK]` 前缀行与退出码**）：

```text

```

退出码：``

---

## 5. 项目结构（解包/打包问题必填）

```text
<项目目录>/
├── config/
│   ├── parts_info
│   ├── super_info            （若有）
│   ├── <分区>_fs_config
│   ├── <分区>_file_contexts
│   ├── <分区>_fs_options
│   └── <分区>_size.txt
└── <分区>/
```

`config/parts_info` 内容：

```json

```

`config/super_info` 关键字段（`metadata_version` / `block_devices[].size` / `header_flags` / `partition_table` 名称与 size）：

```json

```

---

## 6. 已尝试的排查

- [ ] 用 `--dry-run` 确认参数决策
- [ ] 用 `mio-cli list <项目> --mode repack` 确认分区识别
- [ ] 用 `mio-cli info <img>` 确认镜像类型
- [ ] 确认 `config/<分区>_fs_options` 存在（缺失会导致 erofs 回打 UUID 退回默认值）
- [ ] 确认 `config/` 来自**本包**解包，而非其他 ROM
- [ ] 换用 `--merge` / `--overwrite` 重试

补充说明：

```text

```

---

## 7. 附注

- **不要**上传含隐私或版权的完整 ROM；只需相关的 `config/` 文本与日志片段。
- 大文件请贴 `mio-cli info` 输出而非原文件。
- 若与引擎行为有关（如 `lpunpack` / `mkfs.erofs` 的原始报错），请标注是引擎输出还是 CLI 输出。

---

<!--
维护者备注：
- 已知限制见 AGENTS.md「已知限制」，提交前请先核对，避免重复报告。
- 常见问题的非 bug 解释：
  - `[Lpunpack] Cannot get info of this super image`：引擎 finally 里的无条件探测输出，CLI 已在成功路径上过滤
  - `Invalid sparse file format at header magic`：fastbootd 的正常探测输出
-->
