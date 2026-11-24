# 黑苹果本机音频恢复记录

最后实测：2026-11-13。适用于本机 ASUS PRIME B460M-K / Realtek ALC897 / macOS Tahoe 26.3.1。

## 已验证的修复状态

- 故障表现：系统最初没有主板内建音频输出，USB 供电 + 3.5mm 音频输入的音响插在主板绿色接口，无法播放。
- 根因方向：macOS 26 不再提供原有 AppleHDA.kext，原 AppleALC 模拟音频链路因此无法正常建立。
- 修复方式：在 OpenCore EFI 中加入 SimpleHDA 1.0.1；保留原有 Lilu、AppleALC 和启动参数。
- 重启后确认内核扩展已加载：Lilu 1.7.1、AppleALC 1.9.5、SimpleHDA 1.0.1。
- IORegistry 识别到声卡：ASUS PRIME B460M-K ALC897；存在内建输入、内建线路输入、内建输出和内建数码输出。
- 用户实际测试：选择「内建输出」后，播放 macOS Glass.aiff 测试音成功，音响恢复出声。

## 当前 EFI 配置

- EFI 分区标识可能随硬件或分区变化。重新排查时先用 `diskutil list` 和 `diskutil info` 确认实际启动的 EFI 分区，不要盲目沿用历史磁盘标识。
- 驱动路径：`EFI/OC/Kexts/SimpleHDA.kext`。
- OpenCore 配置：`EFI/OC/config.plist` 的 `Kernel -> Add` 中，SimpleHDA 1.0.1 加载项紧跟 AppleALC；仅对 Darwin 25.x（MinKernel 25.0.0，MaxKernel 25.99.99）启用。
- 保留原有启动参数：`alcid=66`（同时还有 `agdpmod=pikera keepsyms=1 debug=0x100 revpatch=sbvmm`）。
- `Kernel -> Quirks -> DisableLinkeditJettison` 保持 `true`。
- EFI 中保留原配置备份：`EFI/OC/config.plist.pre-simplehda-20261113`。安装时已核对备份 SHA-256 与原配置一致。
- 本次没有修改 SIP，没有安装 SimpleHDA 可选 HAL 包，也没有修改系统卷。
- 注意：启动参数记录的 `alcid=66` 与 IORegistry 的 HDAConfigDefault 中显示的 LayoutID=7 是本次读取到的两个不同字段；不要凭这份记录擅自改动 Layout ID 或 boot-args。

## 日常切换声音输出

向日葵的 `OrayVirtualAudioDevice` 可能成为默认输出，导致声音没有从实体音响播放。

优先切换方法：
1. 点击 macOS 菜单栏右上角的声音图标。
2. 在输出设备中选择「内建输出」（系统设置中可能显示为「内置扬声器」）。
3. 如菜单栏没有声音图标：系统设置 → 控制中心 → 声音，开启菜单栏显示；也可打开「系统设置 → 声音 → 输出」直接选择「内建输出」。

## 再次无声时的最短排查

1. 先确认输出设备是不是「内建输出」，不要默认选中 `OrayVirtualAudioDevice`。
2. 检查系统音量和静音状态。
3. 打开「音频 MIDI 设置」（Finder → 应用程序 → 实用工具 → 音频 MIDI 设置，或 Spotlight 搜索“音频 MIDI 设置”），选择「内建输出」，检查是否为 2 声道、44.1 kHz。
4. 若「内建输出」消失，再检查驱动是否加载：`kmutil showloaded | grep -Ei 'SimpleHDA|AppleALC|Lilu'`；检查设备：`system_profiler SPAudioDataType`。
5. 若驱动已加载但没有声音，先收集 `ioreg -r -c IOHDACodecDevice -l` 和 `ioreg -r -c AppleHDADriver -l`，再针对 ALC897 的 pin configuration / Layout 诊断。不要先换 VoodooHDA、改 SIP、重写 EFI 或盲目改 `alcid`。
6. 若需要修改 EFI，先确认实际启动的 EFI 分区，备份当前 `config.plist`，再做最小变更并读回验证。不要覆盖原备份。

本记录只保存这台机器已经验证的事实和恢复路径；未来更换主板、升级 macOS 或更换 EFI 后，必须重新核对版本和设备状态。
