# KernelGKI — Meizu 21 Pro（Flyme 12.7.0.0A）

[![License: GPL v2](https://img.shields.io/badge/License-GPL%20v2-blue.svg)](https://www.gnu.org/licenses/old-licenses/gpl-2.0.en.html)

本项目面向 **Meizu 21 Pro（`meizu21Pro` / `m2481`，SM8650）** 和 Flyme `12.7.0.0A`，提供 GKI 内核适配、编译、验证及原厂 AVB0 重打包流程。

内核基于 AOSP Android 14 / Linux 6.1.25，集成 SukiSU-Nova（`builtin`）、SUSFS 和 KernelPatch（KPM），并提供可选的 Droidspaces 容器支持。在保持原厂 SmartSwap、温控 uclamp、内存调优与 Binder 防骚扰等功能的基础上，项目还包含 KMI/ABI、kCFI 和原厂 vendor hook 适配。

> [!CAUTION]
> **免责声明**
>
> 1. 解锁 Bootloader、刷入第三方内核或修改系统分区，可能导致设备无法启动、数据丢失、保修受影响或部分应用异常。
> 2. 本项目源码、脚本、补丁及 Releases 中的预编译镜像仅供学习与个人研究使用，按“现状”（AS IS）提供，不附带任何明示或暗示的担保。
> 3. 刷机前请完整备份原厂 `boot_a`/`boot_b`、`init_boot_a`/`init_boot_b`、`vbmeta*` 分区及手机内的重要数据。
> 4. 因使用本项目或刷入相关镜像造成的设备损坏、数据丢失或其他损失，均由使用者自行承担。
> 5. 当前构建及实机验证目标仅为 **Meizu 21 Pro（`m2481`）+ Flyme `12.7.0.0A`**。其他机型或系统版本可能存在 KMI/ABI、kCFI 哈希及 AVB SPL 差异，请勿盲目通刷。

---

## 当前版本

当前 Release 为 **v1.6**，提供两个默认内置 KPM 的版本：

- **Droidspaces-KPM**：包含 Droidspaces 容器支持。
- **标准 KPM**：不包含 Droidspaces，适合不需要容器功能的日常使用。

两个版本均基于 SukiSU-Nova `builtin`，并包含本项目的原厂兼容性适配。请前往 [Releases](https://github.com/rexmat123/meizu21pro-gki-kernel/releases/latest) 查看文件、校验和及版本说明。

> [!IMPORTANT]
> v1.6 请搭配 **SukiSU-Nova `c776d8ab`（UAPI `7`）** 管理器使用。刷入前请确认设备型号和系统版本，并核对下载文件的 SHA-256。

---

## 实机验证状态

以下功能在 **Meizu 21 Pro（`m2481`）+ Flyme `12.7.0.0A`** 上完成实机验证：

| 项目 | 验证结果 |
| :--- | :--- |
| 内核基线 | AOSP `deprecated/android14-6.1-2023-10`（`6.1.25-android14-11-maybe-dirty`）+ 官方 `clang-r487747c`；`/proc/version` 与原厂字节级一致 |
| Root 方案 | SukiSU-Nova `builtin`；`uid=0(root)` / `u:r:ksu:s0` 正常 |
| 隐藏框架 | SUSFS `v2.4.0`，包含 `readdir`/`maps` 锁优化及 VFS `lookup_fast`/`stat`/`fd` 内联 O(1) 位检测短路；SukiSU `selinux_hide` 实机生效 |
| KPM | KernelPatch `0xe00` ABI v2 实机激活 |
| Droidspaces | GKI kABI-safe 集成；`mnt`/`pid`/`uts`/`ipc`/`net`/`user`/`cgroup` 命名空间及相关容器功能实测通过 |
| 全机驱动与符号审计 | 696 个内核模块涉及的 **3,281 / 3,281** 个符号匹配；开机模块未发现 `Unknown symbol`、CRC 失配、`CFI failure` 或 `Oops` |
| kCFI 哈希校验 | **30 / 30** 项匹配，覆盖核心函数、魅族/vmscan 回调及 `binder_ioctl -> wait_spam_info` 间调校验 |
| 原厂功能兼容 | 恢复魅族私有温控 uclamp、内存调优、SmartSwap、Binder 冻结防骚扰 hook 与 `wait_spam_info` |
| 开机提速 | `boot_completed` 实测由 `42.53s` 降至 **`21.59s`**（约 `-49.2%`） |
| 内存整理与马达防换出 | 缓解高 ZRAM / SmartSwap 下 `kcompactd0` 活锁；马达 HAL 匿名页实测 `VmSwap=0 kB` |
| 日志与 BPF 审计 | 降低 Go 运行时 `SIGURG (23)` 相关日志，并修复特定 BPF 审计噪声 |
| AVB0 与 `/data` 解密 | 保留原厂 `rollback_index=1696464000` 及 `SPL:0x297A`；Android 14 KeyMint 解密正常 |
| 基础硬件 | Wi-Fi、蓝牙、蜂窝网络/通话、相机、触控均实测正常 |

---

## 目录结构

> 大体积固件、解包镜像、`backup/`、`dist/` 与 `.ko` 等生成文件按 `.gitignore` 规则排除在 Git 版本控制之外。

- `.github/workflows/build-meizu21pro-gki.yml`：单变体构建工作流，负责内核编译、配置与 ABI 校验、KPM 注入及 AVB0 镜像打包。
- `.github/workflows/auto-release-stable.yml`：定时检查 SukiSU-Nova 稳定版；满足条件后构建两个变体，通过门禁后发布 Release。
- `patches/`：在 AOSP `deprecated/android14-6.1-2023-10` 基线上验证的 14 份补丁：
  - `00-susfs-gki-android14-6.1.25.patch`：将 SUSFS `v2.4.0` 移植到 6.1.25；仅修改 `.c`/`Makefile`，避免引入 `include/` 变更造成 KMI 污染。
  - `01-meizu-filename-refcnt-abi.patch`：还原原厂 `struct filename.refcnt` 定义，修复相关 ABI CRC 漂移。
  - `02-meizu-qcom-hw-exports.patch`：补齐 UFS、Wi-Fi / Glink 所需的 Qualcomm 硬件符号导出。
  - `03-meizu-smartswap-zram.patch`：还原 SmartSwap / ZRAM 相关函数导出，并对齐 `android_vh_tune_scan_type` 原厂签名。
  - `04-meizu21pro-kmi-and-kcfi.patch`：声明魅族私有 vendor hook，并还原生成原厂匹配 kCFI 哈希所需的函数可见性。
  - `05-susfs-hotpath-perf.patch`：优化 SUSFS 热路径，并提供可动态切换的日志开关。
  - `06-meizu-uclamp-and-mm-hooks.patch`：还原温控 uclamp 与内存调优 hook，并补齐 MGLRU `shrink_one()` 中的原厂调用点。
  - #`07-selinux-hide-access-seqno.patch`：修复启用 `selinux_hide` 时 SELinux access seqno 检测异常(补丁保留用于历史记录，当前由 workflow 内联实现)。
  - `08-meizu-binder-spam-hooks.patch`：还原 Binder vendor hook 与 `wait_spam_info` 函数指针及其原厂 CRC。
  - `09-susfs-vfs-inline-fastpath.patch`：在 VFS 路径查找、`stat` 和 `/proc` 等热路径增加文件内 O(1) 前置短路。
  - `10-droidspaces-sysvipc-kabi.patch`：使用 `ANDROID_KABI_RESERVE(6..8)` 启用 Droidspaces 所需配置，同时避免 KMI CRC 漂移。
  - `11-boot-cpufreq-boost.patch`：改善开机调频策略，并降低 SukiSU 开机阶段的冗余日志。
  - `12-mm-compaction-and-haptic-swap-opt.patch`：缓解内存整理活锁与 `zone->lock` 争抢，并保护马达 HAL 匿名页不被换出。
  - `13-silence-sigurg-and-bpf-audit-spam.patch`：降低 Go 运行时相关日志噪声，并修复特定 BPF 审计风暴。
- `modules/`：个人自用的可选 KSU 模块，不随 Release 分发。
- `configs/`：
  - `meizu21pro-smartswap-sukisu.fragment`：SukiSU-Nova、SUSFS、KPM 与原厂功能相关基础配置。
  - `droidspaces.fragment`：Droidspaces 可选配置，与 `patches/10-droidspaces-sysvipc-kabi.patch` 配套。
- `specs/`：Flyme `12.7.0.0A` ABI、全机模块符号 CRC、原厂 Boot Header v4 / AVB0 元数据及上游 Release 状态基线。
- `scripts/`：固件解析、ABI/kCFI/Kconfig 审计、Boot 镜像重打包、上游版本检查及本地构建工具。
- `llmdoc/`：项目架构、ABI/kCFI/AVB0 契约及编译刷机指南知识库。

---

## 快速刷入与回滚

### 使用预编译 Release（推荐）

前往本仓库 [Releases](https://github.com/rexmat123/meizu21pro-gki-kernel/releases/latest) 下载对应变体，并先核对 `SHA256SUMS.txt`：

```bash
sha256sum -c SHA256SUMS.txt
```

以下以当前活跃槽位为 `b`、Droidspaces-KPM 版本为例。若当前槽位为 `a`，请将命令中的 `_b` 改为 `_a`，并使用对应槽位的备份文件。

```bash
# 进入 Fastboot 并确认当前活跃槽位
adb reboot bootloader
fastboot getvar current-slot

# 若此前使用过 Magisk / KernelSU / SukiSU LKM 修补 init_boot，
# 先恢复与当前槽位对应的原厂 init_boot.img
fastboot flash init_boot_b /path/to/stock_init_boot.img

# 刷入 Droidspaces-KPM；标准 KPM 版本请替换为对应镜像文件名
fastboot flash boot_b boot-meizu21Pro-12.7.0.0A-6.1.25-SukiSU-Nova-SUSFS-Droidspaces-KPM-v1.6.img

fastboot reboot
```

> [!IMPORTANT]
> 魅族 21 Pro 的启动链要求 `boot` 分区包含有效 AVB Footer，并保留原厂 `AVB0` 的 `rollback_index` 与 `AvbPropertyDescriptor`（`SPL:0x297A`）。自行重打包时请使用项目提供的流程，并保留原厂 AVB 元数据。
>
> 内核内置的是 SukiSU-Nova `builtin`，请使用与当前 Release 匹配的 **SukiSU-Nova `c776d8ab`（UAPI `7`）** 管理器。

### 一键回滚原厂

如遇异常，可在 Fastboot 下刷回提前备份的原厂镜像：

```bash
fastboot flash boot_b /path/to/backup/boot_b.img
fastboot flash init_boot_b /path/to/backup/init_boot_b.img
fastboot reboot
```

---

## 本地构建与 GitHub Actions

### WSL2 本地构建

```bash
# 构建 Droidspaces-KPM
bash scripts/build_wsl2.sh

# 构建标准 KPM（无 Droidspaces）
bash scripts/build_wsl2.sh --no-droidspaces

# 一次构建两个 Release 变体
bash scripts/build_wsl2.sh --all-variants --version v1.6
```

构建脚本复用 `~/kgki_build` 缓存与增量 `out/`，并生成构建产物及 `SHA256SUMS.txt`。

### GitHub Actions 构建

- **自动构建**：定时检查上游 SukiSU-Nova 稳定版；检测到稳定版与 `builtin` 分支同步后，自动构建两个变体并发布 Release。
- **手动构建**：可触发单变体构建工作流，生成经过门禁校验的 `boot.img`、`Image` 与 AnyKernel3 刷机包。

---

## 致谢与许可

本项目基于 [2544312706/meizu21pro-gki-kernel](https://github.com/2544312706/meizu21pro-gki-kernel) fork 并持续修改。感谢上游作者的原始工作；本仓库在此基础上进行了后续适配、补丁开发、审计与自动化构建。上游项目及其他依赖的版权与许可证声明仍以各自仓库为准。

同时感谢以下开源项目与社区工作：

- [FengFaQ/MEIZU21GKI](https://github.com/FengFaQ/MEIZU21GKI)：SM8650 魅族 kCFI、私有 vendor hook 与 Kconfig 适配参考。
- [h1k4r/m2481-kernel](https://github.com/h1k4r/m2481-kernel)：Meizu 21 Pro `m2481` 内核基线及相关 hook / kCFI 交叉核验参考。
- [ravindu644/Droidspaces-OSS](https://github.com/ravindu644/Droidspaces-OSS)：Android 容器运行时与 GKI kABI-safe 方案参考。
- [SukiSU-Nova](https://github.com/SukiSU-Nova/SukiSU-Ultra) 与 [SukiSU_patch](https://github.com/SukiSU-Nova/SukiSU_patch)：内置式 KernelSU 与相关构建组件。
- [susfs4ksu](https://gitlab.com/simonpunk/susfs4ksu)：SUSFS。
- [bmax121/KernelPatch](https://github.com/bmax121/KernelPatch)：KPM 内核模块框架。
- [osm0sis/AnyKernel3](https://github.com/osm0sis/AnyKernel3)：通用内核刷机包模板。

本仓库声明的源码许可为 **GNU General Public License v2.0 only (`GPL-2.0-only`)**。仓库中各组件及上游代码可能受其各自许可证约束；分发源码或衍生作品时，请保留适用的版权、许可证及上游声明。
