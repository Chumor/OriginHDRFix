#!/usr/bin/env python3

import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SHELL = shutil.which("sh")
SERVICE_PATH = "/vendor/bin/hw/vendor.vivo.hardware.configstore@1.0-service"
CONFIG_PATH = "/vendor/etc/vivo_config.ini"
INSTALL_SCRIPT = r"""
ui_print() { printf '%s\n' "$*"; }
abort() { printf '%s\n' "$*" >&2; exit 1; }
ARCH=$1
API=$2
MODPATH=$3
. "$4"
"""


def executable(path: Path, body: str) -> None:
    path.write_text(f"#!{SHELL}\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def system_command_stubs(root: Path) -> dict[str, str]:
    """Isolate Android commands even when the suite runs inside Termux."""
    commands = root / "commands"
    commands.mkdir()
    executable(commands / "znctl", 'printf "znctl %s\\n" "$*"; exit "${ZN_STATUS:-0}"')
    for name in ("setprop", "resetprop"):
        executable(commands / name, 'printf "%s\\n" "$*" >> "$MUTATIONS"; exit "${PROP_STATUS:-0}"')
    executable(commands / "pidof", 'printf "%s\\n" 4242')
    executable(commands / "getprop", r"""
case "$1" in
  init.svc.vivo-configstore-hal-1-0) printf '%s\n' running ;;
  ro.vendor.vivo.hardware.display.xdr:hdrui|ro.vendor.vivo.hardware.display.xdr:ultrahdr) printf '%s\n' true ;;
  ro.vendor.vivo.hardware.display.xdr:is_support_zygote) printf '%s\n' 1 ;;
  ro.build.display.id) printf '%s\n' test-build ;;
  ro.vivo.os.build.display.id) printf '%s\n' 'OriginOS 6' ;;
  *) exit 1 ;;
esac
""")
    executable(commands / "log", 'printf "%s\\n" "$*" >> "$SCRIPT_LOG"')
    executable(commands / "logcat", 'printf "logcat %s\\n" "$*"')
    environment = os.environ.copy()
    environment.update(
        PATH=str(commands),
        MUTATIONS=str(root / "property-requests"),
        SCRIPT_LOG=str(root / "script-log"),
        ZN_STATUS="0",
        PROP_STATUS="0",
    )
    return environment


class CustomizeScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="originhdrfix-install-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.environment = system_command_stubs(self.root)
        grep = shutil.which("grep")
        self.assertIsNotNone(grep, "Required test command is missing: grep")
        (Path(self.environment["PATH"]) / "grep").symlink_to(grep)
        self.module = self.root / "module"
        (self.module / "lib").mkdir(parents=True)
        (self.module / "lib/liboriginhdrfix.so").write_bytes(b"native HDR library")
        shutil.copyfile(ROOT / "module/hdr.prop", self.module / "hdr.prop")
        self.service = self.root / "device" / SERVICE_PATH.lstrip("/")
        self.service.parent.mkdir(parents=True)
        executable(self.service, "exit 0")
        self.config = self.root / "device" / CONFIG_PATH.lstrip("/")
        self.config.parent.mkdir(parents=True)
        self.stock_config = b"[vivo.hardware.display.xdr]\nhdrui=false\nversion=v2.0\n"
        self.config.write_bytes(self.stock_config)
        customize = (ROOT / "module/customize.sh").read_text(encoding="utf-8")
        for original, replacement in (
            (SERVICE_PATH, self.service),
            (CONFIG_PATH, self.config),
        ):
            self.assertIn(original, customize)
            customize = customize.replace(original, str(replacement))
        self.script = self.root / "customize.sh"
        self.script.write_text(customize, encoding="utf-8")

    def install(self, arch: str = "arm64", api: str = "35") -> subprocess.CompletedProcess:
        return subprocess.run(
            [SHELL, "-c", INSTALL_SCRIPT, "customize-test", arch, api, str(self.module), str(self.script)],
            env=self.environment,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_install_preserves_config_and_prints_reboot_guidance(self) -> None:
        installation = self.install()

        self.assertEqual(installation.returncode, 0, installation.stderr)
        self.assertIn("安装后请重启设备；越狱模式请使用软重启", installation.stdout)
        self.assertIn("Reboot your device after installation; use a soft reboot in jailbreak mode.", installation.stdout)
        self.assertEqual(self.config.read_bytes(), self.stock_config)
        self.assertEqual(
            {path.relative_to(self.module).as_posix() for path in self.module.rglob("*") if path.is_file()},
            {"lib/liboriginhdrfix.so", "hdr.prop"},
        )
        self.assertFalse(Path(self.environment["MUTATIONS"]).exists())

    def test_install_rejects_unsupported_platform(self) -> None:
        for arch, api in (("arm", "35"), ("arm64", "34")):
            with self.subTest(arch=arch, api=api):
                installation = self.install(arch, api)
                self.assertNotEqual(installation.returncode, 0)
                self.assertEqual(self.config.read_bytes(), self.stock_config)
                self.assertFalse(Path(self.environment["MUTATIONS"]).exists())

    def test_install_rejects_missing_or_disconnected_zygisk_next(self) -> None:
        for state in ("disconnected", "missing"):
            with self.subTest(zygisk_next=state):
                if state == "missing":
                    (Path(self.environment["PATH"]) / "znctl").unlink()
                else:
                    self.environment["ZN_STATUS"] = "1"
                installation = self.install()
                self.assertNotEqual(installation.returncode, 0)
                self.assertIn("Zygisk Next", installation.stderr)
                self.assertFalse(Path(self.environment["MUTATIONS"]).exists())

    def test_install_rejects_missing_required_files(self) -> None:
        native_library = self.module / "lib/liboriginhdrfix.so"
        for missing in (self.service, self.config, native_library, self.module / "hdr.prop"):
            with self.subTest(missing=missing.name):
                original = missing.read_bytes()
                missing.unlink()
                installation = self.install()
                self.assertNotEqual(installation.returncode, 0)
                self.assertFalse(Path(self.environment["MUTATIONS"]).exists())
                missing.write_bytes(original)
                if missing == self.service:
                    missing.chmod(0o755)
        native_library.write_bytes(b"")
        installation = self.install()
        self.assertNotEqual(installation.returncode, 0)
        self.assertIn("library", installation.stderr)

    def test_install_rejects_config_without_xdr_section(self) -> None:
        unsupported_config = b"[vivo.hardware.display.xdr_video]\napp_hdr=true\n"
        self.config.write_bytes(unsupported_config)

        installation = self.install()

        self.assertNotEqual(installation.returncode, 0)
        self.assertIn("section", installation.stderr)
        self.assertEqual(self.config.read_bytes(), unsupported_config)
        self.assertFalse(Path(self.environment["MUTATIONS"]).exists())


class PostMountScriptTests(unittest.TestCase):
    prefix = "ro.vendor.vivo.hardware.display.xdr:"
    initial_properties = {prefix + "hdrui": "false", prefix + "is_support_zygote": "0"}
    enabled_properties = {prefix + "hdrui": "true", prefix + "ultrahdr": "true", prefix + "is_support_zygote": "1"}

    def prepare_boot(self, **changes: str) -> None:
        directory = tempfile.TemporaryDirectory(prefix="originhdrfix-postmount-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.environment = system_command_stubs(self.root)
        commands = Path(self.environment["PATH"])
        for name in ("awk", "mktemp", "rm", "mkdir", "cp", "chmod", "mv", "grep"):
            target = shutil.which(name)
            self.assertIsNotNone(target, f"Required test command is missing: {name}")
            (commands / name).symlink_to(target)
        executable(commands / "sleep", r"""
read -r seconds unused < "$PROC/uptime"
printf '%s 0\n' "$((${seconds%%.*} + 1))" > "$PROC/uptime"
[ "$FRAMEWORK_ON" != waiting ] || printf '%s\n' 1 > "$FRAMEWORK_FILE"
""")
        proc = self.root / "proc"
        proc.mkdir()
        (proc / "uptime").write_text("1.000 0\n", encoding="utf-8")
        for pid, start in ((4242, 10), (4243, 11)):
            (proc / str(pid) / "fd").mkdir(parents=True)
            stat = " ".join([str(pid), "(configstore)", "S"] + ["0"] * 18 + [str(start)])
            (proc / str(pid) / "stat").write_text(stat + "\n", encoding="utf-8")
            (proc / str(pid) / "maps").write_text("liboriginhdrfix.so\n", encoding="utf-8")
        self.properties = self.root / "properties"
        self.properties.mkdir()
        for key, value in self.initial_properties.items():
            (self.properties / key).write_text(value + "\n", encoding="utf-8")
        (self.properties / "vendor.vivoconfigstore.ready").write_text("true\n", encoding="utf-8")
        (self.properties / "init.svc.zygote").write_text("stopped\n", encoding="utf-8")
        self.adb = self.root / "adb"
        self.module = self.adb / "modules/originhdrfix"
        self.module.mkdir(parents=True)
        shutil.copyfile(ROOT / "module/hdr.prop", self.module / "hdr.prop")
        self.publisher = self.root / "publisher.prop"
        shutil.copyfile(ROOT / "module/hdr.prop", self.publisher)
        for name, content in (("service-pid", "4242\n"), ("generation", "10\n"), ("read-ms", "0\n")):
            (self.root / name).write_text(content, encoding="utf-8")
        self.environment.update(
            PROC=str(proc), PROPERTIES=str(self.properties), SERVICE_PID=str(self.root / "service-pid"),
            GENERATION=str(self.root / "generation"), READ_MS=str(self.root / "read-ms"),
            PUBLISH_FILE=str(self.publisher), PROCESS_STATE="new", HOOK_STATE="ready", WRITE_FAIL="0",
            SERVICE_READY="true", SNAPSHOT_FAIL="0", PROCESS_LOST_AFTER_WRITE="0", FRAMEWORK_RUNNING="0",
            FRAMEWORK_ON="", FRAMEWORK_FILE=str(self.root / "framework-running"),
            AUXILIARY_ZYGOTES="0", FRAMEWORK_STATE_FAIL="",
            MAPS_STATE="hooked", READY_RESET_FAIL="0", DELETE_FAIL="", DELETE_IGNORED="",
        )
        self.environment.update(changes)
        if self.environment["ZN_STATUS"] == "missing":
            (commands / "znctl").unlink()
        executable(commands / "pidof", r"""
case "$*" in
  *zygote*|*system_server*)
    if [ "$FRAMEWORK_RUNNING" = 1 ] || [ -f "$FRAMEWORK_FILE" ]; then
      printf '%s\n' 7000
    elif [ "$AUXILIARY_ZYGOTES" = 1 ] && [ "$*" != system_server ]; then
      printf '%s\n' '1679 2225'
    else
      exit 1
    fi ;;
  vendor.vivo.hardware.configstore@1.0-service)
    read -r pid < "$SERVICE_PID"
    printf '%s\n' "$pid" ;;
  *) exit 1 ;;
esac
""")
        executable(commands / "getprop", r"""
[ "$1" != "$FRAMEWORK_STATE_FAIL" ] || exit 1
if [ "$1" = init.svc.zygote ] && [ -f "$FRAMEWORK_FILE" ]; then
  printf '%s\n' running
  exit 0
fi
if [ "$1" = init.svc.vivo-configstore-hal-1-0 ]; then
  printf '%s\n' running
  exit 0
fi
case "$1" in ro.vendor.vivo.hardware.display.xdr:*) [ "$SNAPSHOT_FAIL" = 0 ] || exit 1 ;; esac
if [ "$FRAMEWORK_ON" = before_restart ] && [ "$1" = ro.vendor.vivo.hardware.display.xdr:is_support_zygote ]; then
  printf '%s\n' 1 > "$FRAMEWORK_FILE"
fi
if [ -f "$PROPERTIES/$1" ]; then
  IFS= read -r value < "$PROPERTIES/$1"
  printf '%s\n' "$value"
else
  printf '%s\n' "${2-}"
fi
""")
        executable(commands / "setprop", r"""
printf 'setprop %s\n' "$*" >> "$MUTATIONS"
[ "$*" = 'ctl.restart vivo-configstore-hal-1-0' ] || exit 1
[ "$PROP_STATUS" = 0 ] || exit 1
read -r pid < "$SERVICE_PID"
read -r generation < "$GENERATION"
if [ "$PROCESS_STATE" != unchanged ]; then
  generation=$((generation + 1))
  if [ "$PROCESS_STATE" != reused ]; then
    if [ "$pid" = 4242 ]; then pid=4243; else pid=4242; fi
  fi
  printf '%s\n' "$pid" > "$SERVICE_PID"
  printf '%s\n' "$generation" > "$GENERATION"
  printf '%s (configstore) S 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %s\n' \
    "$pid" "$generation" > "$PROC/$pid/stat"
fi
case "$MAPS_STATE" in
  clean) printf '%s\n' libconfigstoreutils.so > "$PROC/$pid/maps" ;;
  hooked) printf '%s\n' 'liboriginhdrfix.so (deleted)' > "$PROC/$pid/maps" ;;
  missing) rm -f "$PROC/$pid/maps" ;;
  *) exit 1 ;;
esac
awk '{printf "%.0f\n", int($1 * 1000) + 1}' "$PROC/uptime" > "$READ_MS"
while IFS='=' read -r key value; do
  [ -f "$PROPERTIES/$key" ] || printf '%s\n' "$value" > "$PROPERTIES/$key"
done < "$PUBLISH_FILE"
printf '%s\n' "$SERVICE_READY" > "$PROPERTIES/vendor.vivoconfigstore.ready"
read -r boot_ms < "$READ_MS"
rm -f "$PROC/$pid/fd/9"
case "$HOOK_STATE" in
  failed|missing) : ;;
  *)
    outcome=ready
    [ "$HOOK_STATE" != rejected ] || outcome=failed
    [ "$HOOK_STATE" != stale ] || boot_ms=999
    status_pid=$pid
    [ "$HOOK_STATE" != wrong_pid ] || status_pid=9999
    [ "$HOOK_STATE" != malformed ] || boot_ms=invalid
    printf '%s %s %s\n' "$status_pid" "$boot_ms" "$outcome" > "$PROC/$pid/fd/9" ;;
esac
[ "$FRAMEWORK_ON" != restart ] || printf '%s\n' 1 > "$FRAMEWORK_FILE"
""")
        executable(commands / "logcat", 'exit 1')
        executable(commands / "readlink", r"""
[ -f "$1" ] || exit 1
printf '%s\n' '/memfd:originhdrfix-status (deleted)'
""")
        executable(commands / "resetprop", r"""
printf 'resetprop %s\n' "$*" >> "$MUTATIONS"
[ "$1" = -n ] || exit 1
shift
if [ "$1" = --file ]; then
  written=0
  while IFS='=' read -r key value; do
    printf '%s\n' "$value" > "$PROPERTIES/$key"
    written=$((written + 1))
    [ "$written" != "$WRITE_FAIL" ] || exit 1
  done < "$2"
  [ "$FRAMEWORK_ON" != sync ] || printf '%s\n' 1 > "$FRAMEWORK_FILE"
  if [ "$PROCESS_LOST_AFTER_WRITE" = 1 ]; then
    read -r pid < "$SERVICE_PID"
    read -r generation < "$GENERATION"
    generation=$((generation + 1))
    printf '%s (configstore) S 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %s\n' \
      "$pid" "$generation" > "$PROC/$pid/stat"
  fi
elif [ "$1" = --delete ]; then
  [ "$2" != "$DELETE_FAIL" ] || exit 1
  [ "$2" != "$DELETE_IGNORED" ] || exit 0
  rm -f "$PROPERTIES/$2"
else
  if [ "$1" = vendor.vivoconfigstore.ready ] && [ "$2" = false ]; then
    case "$READY_RESET_FAIL" in 1) exit 1 ;; 2) exit 0 ;; esac
  fi
  printf '%s\n' "$2" > "$PROPERTIES/$1"
fi
""")
        script = (ROOT / "module/post-mount.sh").read_text(encoding="utf-8")
        script = script.replace("/proc/", str(proc) + "/").replace("/data/adb/", str(self.adb) + "/")
        self.script = self.module / "post-mount.sh"
        self.script.write_text(script, encoding="utf-8")
        self.callback = self.adb / "post-mount.d/originhdrfix-refresh.sh"

    def refresh(self, script: Path | None = None, **changes: str) -> tuple[subprocess.CompletedProcess, str, dict[str, str]]:
        self.environment.update(changes)
        mutations = Path(self.environment["MUTATIONS"])
        if mutations.exists():
            mutations.unlink()
        completed = subprocess.run([SHELL, str(script or self.script)], cwd=self.root, env=self.environment,
                                   capture_output=True, text=True, timeout=10)
        requests = mutations.read_text() if mutations.exists() else ""
        values = {p.name: p.read_text().strip() for p in self.properties.iterdir() if p.name.startswith(self.prefix)}
        self.assertEqual(list(self.adb.rglob(".properties.*")), [])
        self.assertEqual(list(self.adb.rglob(".originhdrfix*")), [])
        return completed, requests, values

    def boot(self, **changes: str) -> tuple[subprocess.CompletedProcess, str, dict[str, str]]:
        self.prepare_boot(**changes)
        return self.refresh()

    def test_status_feedback_syncs_properties_without_logcat_with_reused_pid(self) -> None:
        for changes in ({}, {"PROCESS_STATE": "reused"}):
            with self.subTest(changes=changes):
                completed, requests, values = self.boot(**changes)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(requests.count("ctl.restart vivo-configstore-hal-1-0\n"), 1)
                self.assertEqual(values, self.enabled_properties)
                self.assertLess(requests.index("resetprop -n vendor.vivoconfigstore.ready false\n"),
                                requests.index("setprop ctl.restart vivo-configstore-hal-1-0\n"))
                self.assertTrue(self.callback.is_file())
                self.assertEqual(self.callback.stat().st_mode & 0o777, 0o700)

    def test_unverified_startup_preserves_properties(self) -> None:
        for changes in ({"HOOK_STATE": "failed"}, {"HOOK_STATE": "rejected"}, {"HOOK_STATE": "stale"},
                        {"HOOK_STATE": "missing"}, {"HOOK_STATE": "malformed"}, {"HOOK_STATE": "wrong_pid"},
                        {"PROCESS_STATE": "unchanged"}, {"SERVICE_READY": "false"}, {"ZN_STATUS": "1"},
                        {"ZN_STATUS": "missing"}, {"SNAPSHOT_FAIL": "1"},
                        {"READY_RESET_FAIL": "1"}, {"READY_RESET_FAIL": "2"}):
            with self.subTest(changes=changes):
                completed, requests, values = self.boot(**changes)
                self.assertNotEqual(completed.returncode, 0)
                self.assertNotIn("resetprop -n --file", requests)
                self.assertEqual(values, self.initial_properties)

    def test_running_framework_skips_refresh_without_changing_properties(self) -> None:
        completed, requests, values = self.boot(FRAMEWORK_RUNNING="1")

        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(requests, "")
        self.assertEqual(values, self.initial_properties)
        self.assertFalse(self.callback.exists())

    def test_vivo_auxiliary_zygotes_do_not_block_framework_refresh(self) -> None:
        for primary, secondary in (("stopped", ""), ("stopped", "stopped"), ("", "")):
            with self.subTest(primary=primary, secondary=secondary):
                self.prepare_boot(AUXILIARY_ZYGOTES="1")
                for service, state in (("zygote", primary), ("zygote_secondary", secondary)):
                    (self.properties / f"init.svc.{service}").write_text(state + "\n", encoding="utf-8")

                completed, requests, values = self.refresh()

                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(requests.count("ctl.restart vivo-configstore-hal-1-0\n"), 1)
                self.assertEqual(values, self.enabled_properties)
                self.assertTrue(self.callback.is_file())

    def test_active_zygote_service_skips_refresh_without_changing_properties(self) -> None:
        for service in ("zygote", "zygote_secondary"):
            for state in ("running", "stopping", "restarting", "unknown"):
                with self.subTest(service=service, state=state):
                    self.prepare_boot()
                    (self.properties / f"init.svc.{service}").write_text(state + "\n", encoding="utf-8")

                    completed, requests, values = self.refresh()

                    self.assertNotEqual(completed.returncode, 0)
                    self.assertEqual(requests, "")
                    self.assertEqual(values, self.initial_properties)
                    self.assertFalse(self.callback.exists())

    def test_unreadable_zygote_state_skips_refresh_without_changing_properties(self) -> None:
        for service in ("zygote", "zygote_secondary"):
            with self.subTest(service=service):
                completed, requests, values = self.boot(FRAMEWORK_STATE_FAIL=f"init.svc.{service}")

                self.assertNotEqual(completed.returncode, 0)
                self.assertEqual(requests, "")
                self.assertEqual(values, self.initial_properties)
                self.assertFalse(self.callback.exists())

    def test_framework_start_during_enable_aborts_and_restores_properties(self) -> None:
        for stage in ("before_restart", "restart", "waiting", "sync"):
            with self.subTest(stage=stage):
                completed, requests, values = self.boot(
                    FRAMEWORK_ON=stage, SERVICE_READY="false" if stage == "waiting" else "true",
                )
                self.assertNotEqual(completed.returncode, 0)
                self.assertEqual(values, self.initial_properties)
                self.assertNotIn("event=boot_ready", Path(self.environment["SCRIPT_LOG"]).read_text())
                if stage != "sync":
                    self.assertNotIn("resetprop -n --file", requests)
                if stage == "before_restart":
                    self.assertNotIn("ctl.restart", requests)

    def test_framework_start_during_restore_preserves_callback_for_retry(self) -> None:
        completed, _, _ = self.boot()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        (self.module / "disable").touch()
        self.publisher.write_text("", encoding="utf-8")

        completed, _, values = self.refresh(self.callback, FRAMEWORK_ON="restart", MAPS_STATE="clean")

        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(values, self.enabled_properties)
        self.assertTrue(self.callback.is_file())
        self.assertNotIn("event=restore_ready", Path(self.environment["SCRIPT_LOG"]).read_text())
        Path(self.environment["FRAMEWORK_FILE"]).unlink()
        completed, _, values = self.refresh(self.callback, FRAMEWORK_ON="")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(values, {})
        self.assertFalse(self.callback.exists())

    def test_rejected_restart_restores_previous_readiness(self) -> None:
        completed, requests, values = self.boot(PROP_STATUS="1")

        self.assertNotEqual(completed.returncode, 0)
        self.assertNotIn("resetprop -n --file", requests)
        self.assertEqual(values, self.initial_properties)
        self.assertEqual((self.properties / "vendor.vivoconfigstore.ready").read_text().strip(), "true")

    def test_unavailable_cleanup_directory_prevents_enable(self) -> None:
        self.prepare_boot()
        self.callback.parent.write_text("not a directory", encoding="utf-8")

        completed, requests, values = self.refresh()

        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(requests, "")
        self.assertEqual(values, self.initial_properties)

    def test_partial_write_or_process_change_restores_previous_properties(self) -> None:
        for changes in ({"WRITE_FAIL": "1"}, {"WRITE_FAIL": "2"}, {"PROCESS_LOST_AFTER_WRITE": "1"}):
            with self.subTest(changes=changes):
                completed, _, values = self.boot(**changes)
                self.assertNotEqual(completed.returncode, 0)
                self.assertEqual(values, self.initial_properties)
                self.assertTrue(self.callback.is_file())

    def test_cleanup_callback_preserves_enabled_module_without_refreshing(self) -> None:
        completed, _, _ = self.boot()
        self.assertEqual(completed.returncode, 0, completed.stderr)

        completed, requests, values = self.refresh(self.callback, ZN_STATUS="1", FRAMEWORK_RUNNING="1")

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(requests, "")
        self.assertEqual(values, self.enabled_properties)
        self.assertTrue(self.callback.is_file())

    def test_disable_or_uninstall_republishes_vendor_properties_and_removes_callback(self) -> None:
        # A soft reboot used to leave a deleted HDR library and forced properties alive in ConfigStore.
        for state, stock in (
            ("disable", {}),
            ("remove", {self.prefix + "hdrui": "false", self.prefix + "ultrahdr": "true",
                        self.prefix + "is_support_zygote": "1"}),
            ("uninstalled", {self.prefix + "hdrui": "false", self.prefix + "is_support_zygote": "1"}),
        ):
            with self.subTest(state=state, stock=stock):
                completed, _, _ = self.boot()
                self.assertEqual(completed.returncode, 0, completed.stderr)
                completed, _, _ = self.refresh()
                self.assertEqual(completed.returncode, 0, completed.stderr)
                if state == "uninstalled":
                    shutil.rmtree(self.module)
                else:
                    (self.module / state).touch()
                self.publisher.write_text("".join(f"{key}={value}\n" for key, value in stock.items()), encoding="utf-8")

                completed, requests, values = self.refresh(self.callback, MAPS_STATE="clean", ZN_STATUS="1")

                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(values, stock)
                self.assertEqual(requests.count("setprop ctl.restart vivo-configstore-hal-1-0\n"), 1)
                restart = requests.index("setprop ctl.restart vivo-configstore-hal-1-0\n")
                for property in self.enabled_properties:
                    self.assertLess(requests.index(f"resetprop -n --delete {property}\n"), restart)
                self.assertNotIn("resetprop -n --file", requests)
                self.assertFalse(self.callback.exists())

    def test_failed_restore_rolls_back_properties_and_keeps_callback_for_retry(self) -> None:
        for changes in ({"MAPS_STATE": "hooked"}, {"MAPS_STATE": "missing"}, {"PROCESS_STATE": "unchanged"},
                        {"SERVICE_READY": "false"}, {"DELETE_FAIL": self.prefix + "ultrahdr"},
                        {"DELETE_IGNORED": self.prefix + "ultrahdr"}, {"READY_RESET_FAIL": "1"}):
            with self.subTest(changes=changes):
                completed, _, _ = self.boot()
                self.assertEqual(completed.returncode, 0, completed.stderr)
                (self.module / "disable").touch()
                self.publisher.write_text("", encoding="utf-8")
                completed, _, values = self.refresh(self.callback, **changes)

                self.assertNotEqual(completed.returncode, 0)
                self.assertEqual(values, self.enabled_properties)
                self.assertTrue(self.callback.is_file())

                completed, _, values = self.refresh(self.callback, MAPS_STATE="clean", PROCESS_STATE="new",
                                                    SERVICE_READY="true", DELETE_FAIL="", DELETE_IGNORED="",
                                                    READY_RESET_FAIL="0")
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(values, {})
                self.assertFalse(self.callback.exists())


class ActionScriptTests(unittest.TestCase):
    def test_collects_device_and_hook_diagnostics_and_cleans_up(self) -> None:
        for dumpsys_status, tar_failure in ((0, False), (1, False), (0, True)):
            with self.subTest(dumpsys_status=dumpsys_status, tar_failure=tar_failure):
                with tempfile.TemporaryDirectory(prefix="originhdrfix-action-") as directory:
                    root = Path(directory)
                    environment = system_command_stubs(root)
                    commands = Path(environment["PATH"])
                    for name in ("mktemp", "rm", "date", "mkdir", "dirname", "cp", "tar", "gzip", "chmod"):
                        target = shutil.which(name)
                        self.assertIsNotNone(target, f"Required test command is missing: {name}")
                        (commands / name).symlink_to(target)
                    executable(commands / "dumpsys", f'printf "dumpsys %s\\n" "$*"; exit {dumpsys_status}')
                    if tar_failure:
                        (commands / "tar").unlink()
                        executable(commands / "tar", "exit 1")
                    module = root / "module"
                    device = root / "device"
                    downloads = root / "Download"
                    files = {
                        "vendor/etc/vivo_config.ini": b"stock HDR configuration",
                        "vendor/etc/displayconfig/display test.xml": b"<display />",
                        "sys/lcm/panel_name": b"test_panel",
                        "sys/lcm/panel_info": b"panel info",
                        "sys/lcm/error_info": b"no error",
                        "sys/lcm/bl_level": b"1200",
                        "system/etc/LcmConfig/LcmBrightnessConfig.json": b"stock panel calibration",
                        "system/etc/LcmConfig/XdrBrightnessConfig.json": b"{}",
                        "system/framework/vivo-framework.jar": b"vivo framework bytes",
                        "system/framework/vivo-services.jar": b"vivo services bytes",
                    }
                    module_files = {
                        "module.prop": b"id=originhdrfix\n",
                        "hdr.prop": b"boot HDR properties",
                        "zn_modules.txt": b"native ConfigStore module registration",
                    }
                    for base, entries in ((device, files), (module, module_files)):
                        for name, content in entries.items():
                            path = base / name
                            path.parent.mkdir(parents=True, exist_ok=True)
                            path.write_bytes(content)
                    script = (ROOT / "module/action.sh").read_text(encoding="utf-8")
                    for partition in ("vendor", "sys", "system"):
                        script = script.replace(f"\n  /{partition}/", f"\n  {device}/{partition}/")
                    script = script.replace("/sdcard/Download", str(downloads))
                    action = module / "action.sh"
                    action.write_text(script, encoding="utf-8")
                    report = subprocess.run(
                        [SHELL, str(action)],
                        cwd=root,
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    self.assertEqual(list(module.glob(".bugreport.*")), [])
                    reports = list(downloads.glob("OriginHDRFix_bugreport_*.tar.gz"))
                    if tar_failure:
                        self.assertNotEqual(report.returncode, 0)
                        self.assertEqual(reports, [])
                        self.assertNotIn("Saved to:", report.stdout)
                        continue
                    self.assertEqual(report.returncode, 0, report.stderr)
                    self.assertEqual(len(reports), 1)
                    expected = {str(device / name).lstrip("/"): content for name, content in files.items()
                                if not name.endswith(".jar")}
                    expected.update({"module/" + name: content for name, content in module_files.items()})
                    expected.update({
                        "display.txt": b"dumpsys display\n",
                        "surfaceflinger.txt": b"dumpsys SurfaceFlinger\n",
                        "hook-log.txt": b"logcat -d -v monotonic -s OriginHDRFix:I *:S\n",
                        "display-log.txt": b"logcat -d -t 3000 -v monotonic -s SurfaceFlinger:I AppHdrController:I VivoConfigStore:I PQ:W *:S\n",
                        "hook-status.txt": (
                            b"Build:\ntest-build\nOriginOS 6\nConfigStore PID:\n4242\nConfigStore state:\nrunning\n"
                            b"hdrui=true\nultrahdr=true\nis_support_zygote=1\nznctl status\n"
                        ),
                    })
                    with tarfile.open(reports[0]) as archive:
                        members = {entry.name.removeprefix("./"): entry for entry in archive if entry.isfile()}
                        self.assertEqual(set(members), set(expected))
                        for name, content in expected.items():
                            self.assertEqual(archive.extractfile(members[name]).read(), content)
                    self.assertIn(str(reports[0]), report.stdout)
                    self.assertFalse(Path(environment["MUTATIONS"]).exists())


if __name__ == "__main__":
    unittest.main()
