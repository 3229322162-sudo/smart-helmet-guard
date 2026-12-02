# 第三方来源与许可核对

本项目由Angel自行提供且有权授权的代码采用根目录MIT许可证。本文件记录第三方来源；项目许可证不替代第三方原始署名和许可。

- `max30102/__init__.py` 保留原文件头的SparkFun MAX3010x Sensor Library、Peter Jansen / Nathan Seidle、kandizzy移植及n-elia署名与BSD提示，没有因为本项目选择MIT而改写原始文件头。2026-12-02核对的n-elia上游采用MIT，许可副本见 `licenses/MAX30102-n-elia-MIT.txt`；SparkFun上游许可文件的Code部分采用MIT，副本见 `licenses/SparkFun-MIT.txt`。来源和历史提示说明见 `licenses/README.md`。历史kandizzy来源未取得独立LICENSE文件，未代替其补写许可。
- `quectel`、`Qth`、`machine` 等由目标固件提供；候选源码包没有复制厂商固件、SDK 二进制或参考 PDF。它们的获取与分发条件应以对应版本的原许可为准。
- LCD 的 `st7735` 实现不在本源码包中，按目标固件能力作为可选依赖；缺失时降级。
- 项目公开作者署名为 **Angel**，项目原创代码采用MIT。公开材料中的实拍由项目作者提供，软件架构图和流程图依据项目代码绘制；厂商资料只保留获取信息，不将厂商固件或整份PDF纳入本项目MIT授权。
