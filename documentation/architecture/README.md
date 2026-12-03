# 架构规格

- [分层规则](LAYERS.md)：domain / application / infrastructure / interface / composition root 的职责与依赖约束。
- [端口规格](PORTS.md)：application.ports 的协议、错误与适配器映射。

本目录是重构的 SDD 唯一规格来源；实现必须与规格一致，先测试后实现，不保留兼容别名。