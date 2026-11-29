#!/system/bin/sh

[ "$ARCH" = "arm64" ] || abort "! Only arm64 devices are supported"
[ "$API" -ge 35 ] || abort "! Android 15 or newer is required"
command -v znctl >/dev/null 2>&1 || abort "! Zygisk Next is required"
znctl status >/dev/null 2>&1 || abort "! Zygisk Next is not running"
[ -x /vendor/bin/hw/vendor.vivo.hardware.configstore@1.0-service ] \
  || abort "! The expected Vivo ConfigStore service was not found"
[ -r /vendor/etc/vivo_config.ini ] || abort "! The Vivo configuration is not readable"
grep -Eiq '^[[:space:]]*\[vivo\.hardware\.display\.xdr\][[:space:]]*([#;].*)?$' /vendor/etc/vivo_config.ini \
  || abort "! The Vivo HDR configuration section was not found"
[ -s "$MODPATH/lib/liboriginhdrfix.so" ] || abort "! The native HDR library is missing"
[ -s "$MODPATH/hdr.prop" ] || abort "! The HDR property file is missing"

ui_print "- 安装后请重启设备；越狱模式请使用软重启"
ui_print "- Reboot your device after installation; use a soft reboot in jailbreak mode."
