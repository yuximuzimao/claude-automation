# Leatrix Plus 原始数据源

`Leatrix_Plus.zip` 是本项目导入系统飞行秒数时使用的原始插件包，由用户提供。

- 规范本地路径：`data/sources/leatrix/Leatrix_Plus.zip`
- 当前版本：toc `3.80.12`，内部构建号 `548699`
- SHA-256：`0516c2f75c64a4bc4504a477794e0b8c094389c2db362650279395cdf96665b2`
- 用途：由 `scripts/import_leatrix_flight_times.py` 生成 `data/timing/leatrix-flight-times.json`。航段绑定和重算见 [Timing 规则](../../../docs/rules/timing-and-benchmarking.md)。
- 生命周期：接入和验收完成前保留；派生数据能够独立重建并验证后，原始ZIP不再使用，应移入废纸篓。
- Git：ZIP只保留在本地工作区，不提交；README记录其位置、用途和清理条件。
