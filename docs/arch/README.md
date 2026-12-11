# mio-cli 架构文档

这套文档讲的是 **mio-cli 为什么这样设计**、**哪些约束不能碰**、**有哪些易错点**，不是 API 手册。函数签名直接看源码，这里只承载设计意图与不变量。

## 专题导航

```mermaid
flowchart LR
    index["架构文档索引"]

    subgraph understand["理解系统"]
        overview["overview<br/>分层与模块"]
        dataflow["data-flow<br/>解包/打包链路"]
        safety["safety-model<br/>非破坏性边界"]
        cache["cache-system<br/>指纹与状态机"]
    end

    subgraph maintain["修改系统"]
        engine["engine-integration<br/>引擎集成"]
        build["build-and-release<br/>构建与发布"]
        extend["extending<br/>扩展指南"]
    end

    index --> understand
    index --> maintain
    overview --> dataflow
    dataflow --> safety
    safety --> cache
    engine --> extend
    build --> extend
```

7 篇文档分两组：**理解系统**（先读懂它怎么跑）与**修改系统**（动手改之前必读）。箭头是推荐的阅读前置关系——读懂数据流再读安全模型，理解缓存后再看扩展点。

## 推荐阅读顺序

### 新人首次上手

1. [overview.md](overview.md) —— 四层架构与 14 个模块职责，先看清整体形状
2. [data-flow.md](data-flow.md) —— 跟着一次 `unpack` 和一次 `pack` 走完整链路
3. [safety-model.md](safety-model.md) —— 理解"非破坏性"是怎么被强制保证的
4. [cache-system.md](cache-system.md) —— 缓存为什么能续跑、为什么能安全删除

### 要改代码

1. [engine-integration.md](engine-integration.md) —— 引擎是外部只读依赖，bootstrap 顺序有铁律
2. [extending.md](extending.md) —— 新增镜像类型 / 容器格式 / 打包器 / 子命令的接入点
3. [build-and-release.md](build-and-release.md) —— 改完怎么构建、release 与 dev 的差别

### 只想用工具

去看 [../commands.md](../commands.md)（指令手册）。

## 文档列表

| 文件 | 解决什么问题 |
| --- | --- |
| [overview.md](overview.md) | 项目整体由哪几层、哪几个模块组成，依赖方向如何 |
| [data-flow.md](data-flow.md) | 一次解包/打包从入口到产物落地，经过哪些阶段、写哪些目录 |
| [safety-model.md](safety-model.md) | 怎么保证绝不删除用户文件、绝不改写输入 |
| [cache-system.md](cache-system.md) | 缓存如何寻址、如何续跑、如何被安全回收 |
| [engine-integration.md](engine-integration.md) | 如何依赖外部引擎而不修改它，有哪些必须遵守的初始化顺序 |
| [build-and-release.md](build-and-release.md) | 如何从源码构建出 release/dev 产物，版本号从哪里来 |
| [extending.md](extending.md) | 要支持新的镜像格式/容器/打包器时，改哪几处 |

## 相关文档

- 指令手册：[../commands.md](../commands.md)
