# OriginHDRFix

[English](README_EN.md) | **简体中文**

OriginHDRFix 是面向 OriginOS 的 KernelSU 模块，用于恢复支持应用的 HDR 高亮显示。

## 兼容性

已测试适配 OriginOS 6 和 5，其他版本请自行验证并反馈。

## 安装

1. 确认 Zygisk Next 已安装并运行
2. 安装 OriginHDRFix
3. 重启设备（越狱模式使用 KernelSU 软重启）

升级时直接覆盖安装。停用或卸载后，也需按上述方式重启以刷新 HDR 缓存。

## 排错与反馈

若未生效或显示异常，在 KernelSU 使用本模块的操作按钮导出诊断归档，并与 KernelSU bugreport 一同提交。
归档保存在 `/sdcard/Download/OriginHDRFix_bugreport_YYYY-MM-DD_HH_MM_SS.tar.gz`。

## 许可证

OriginHDRFix 采用 GNU General Public License v3.0 发布。详情请参阅 [LICENSE](../LICENSE)。
