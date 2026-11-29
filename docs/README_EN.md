# OriginHDRFix

**English** | [简体中文](README.md)

OriginHDRFix is a KernelSU module that restores HDR highlights in supported apps on OriginOS.

## Compatibility

Tested on OriginOS 6 and 5. Please test other versions yourself and report your results.

## Installation

1. Ensure Zygisk Next is installed and running.
2. Install OriginHDRFix.
3. Reboot the device (use KernelSU's soft reboot in jailbreak mode).

Install over the previous version to upgrade. After disabling or uninstalling, reboot using the same method to refresh HDR caches.

## Troubleshooting and feedback

If HDR does not work or you encounter display issues, use the module action button in KernelSU to export diagnostics
and submit the archive along with a KernelSU bugreport.
The archive is saved as `/sdcard/Download/OriginHDRFix_bugreport_YYYY-MM-DD_HH_MM_SS.tar.gz`.

## License

OriginHDRFix is licensed under the GNU General Public License v3.0. See [LICENSE](../LICENSE) for details.
