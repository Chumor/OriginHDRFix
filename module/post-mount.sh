#!/system/bin/sh

MODDIR=${0%/*}
restore_script=/data/adb/post-mount.d/originhdrfix-refresh.sh
operation=enable
if [ "$0" = "$restore_script" ]; then
  MODDIR=/data/adb/modules/originhdrfix
  if [ -d "$MODDIR" ] && [ ! -f "$MODDIR/disable" ] && [ ! -f "$MODDIR/remove" ]; then
    exit 0
  fi
  operation=restore
fi
umask 077

# Zygisk Next registers native modules in post-fs-data, before this KernelSU stage.
if [ "$operation" = enable ] && { ! command -v znctl >/dev/null 2>&1 || ! znctl status >/dev/null 2>&1; }; then
  log -p e -t OriginHDRFix "event=restart_skipped reason=zygisk_next_unavailable"
  exit 1
fi

if ! command -v resetprop >/dev/null 2>&1; then
  log -p e -t OriginHDRFix "event=restart_skipped reason=resetprop_unavailable"
  exit 1
fi

framework_stopped() {
  # Vivo's auxiliary zygotes share process names with the primary framework.
  for framework_service in zygote zygote_secondary; do
    framework_state=$(getprop "init.svc.$framework_service") || {
      log -p e -t OriginHDRFix "event=restart_skipped reason=framework_state_unavailable service=$framework_service"
      return 1
    }
    case "$framework_state" in
      ''|stopped) ;;
      *)
        log -p e -t OriginHDRFix "event=restart_skipped reason=framework_running service=$framework_service state=$framework_state"
        return 1 ;;
    esac
  done
  system_server_pids=$(pidof system_server)
  if [ -n "$system_server_pids" ]; then
    log -p e -t OriginHDRFix "event=restart_skipped reason=framework_running system_server=$system_server_pids"
    return 1
  fi
}
framework_stopped || exit 1

process_start() {
  [ -n "$1" ] && awk '{print $22}' "/proc/$1/stat" 2>/dev/null
}

boot_millis() {
  awk '{printf "%.0f", int($1 * 1000)}' /proc/uptime
}

hook_result() {
  for status_fd in /proc/"$current_pid"/fd/*; do
    [ "$(readlink "$status_fd")" = '/memfd:originhdrfix-status (deleted)' ] || continue
    if IFS=' ' read -r status_pid status_ms status_outcome status_extra < "$status_fd"; then
      case "$status_ms" in ''|*[!0-9]*) continue ;; esac
      [ "$status_pid" = "$current_pid" ] && [ "$status_ms" -ge "$started_ms" ] \
        && [ -z "$status_extra" ] || continue
      case "$status_outcome" in ready|failed) printf '%s\n' "$status_outcome"; return ;; esac
    fi
  done
}

service_ready() {
  state=$(getprop init.svc.vivo-configstore-hal-1-0) || return 1
  ready=$(getprop vendor.vivoconfigstore.ready) || return 1
  [ "$state" = running ] && [ "$ready" = true ] \
    && [ "$(pidof vendor.vivo.hardware.configstore@1.0-service)" = "$current_pid" ] \
    && [ "$(process_start "$current_pid")" = "$current_start" ] \
    && [ "$current_pid:$current_start" != "$previous_pid:$previous_start" ]
}

register_restore_script() {
  mkdir -p "${restore_script%/*}" || return 1
  staged_script=$(mktemp /data/adb/.originhdrfix-refresh.XXXXXX) || return 1
  if cp "$0" "$staged_script" && chmod 0700 "$staged_script" && mv -f "$staged_script" "$restore_script"; then
    return 0
  fi
  rm -f "$staged_script"
  return 1
}

restore_readiness() {
  if [ "$previous_ready" = "$missing" ]; then
    observed=$(getprop vendor.vivoconfigstore.ready "$missing") || return 1
    [ "$observed" = "$missing" ] || resetprop -n --delete vendor.vivoconfigstore.ready || return 1
  else
    resetprop -n vendor.vivoconfigstore.ready "$previous_ready" || return 1
  fi
  observed=$(getprop vendor.vivoconfigstore.ready "$missing") || return 1
  [ "$observed" = "$previous_ready" ]
}

backup=$(mktemp "${0%/*}/.properties.XXXXXX") || exit 1
missing=__originhdrfix_missing__
properties_changed=0
trap 'rm -f "$backup"' EXIT
for attribute in hdrui ultrahdr is_support_zygote; do
  property="ro.vendor.vivo.hardware.display.xdr:$attribute"
  original=$(getprop "$property" "$missing") || {
    log -p e -t OriginHDRFix "event=property_sync_failed reason=snapshot_failed property=$property"
    exit 1
  }
  printf '%s=%s\n' "$property" "$original" >> "$backup" || exit 1
done

properties_match() {
  while IFS='=' read -r property enabled; do
    observed=$(getprop "$property" "$missing") || return 1
    [ "$observed" = "$enabled" ] || return 1
  done < "$1"
}

clear_hdr_properties() {
  while IFS='=' read -r property original; do
    framework_stopped || return 1
    observed=$(getprop "$property" "$missing") || return 1
    [ "$observed" = "$missing" ] || resetprop -n --delete "$property" || return 1
    observed=$(getprop "$property" "$missing") || return 1
    [ "$observed" = "$missing" ] || return 1
  done < "$backup"
}

restore_properties() {
  restored=1
  while IFS='=' read -r property original; do
    observed=$(getprop "$property" "$missing") || restored=0
    [ "$observed" = "$original" ] && continue
    if [ "$original" = "$missing" ]; then
      resetprop -n --delete "$property" || restored=0
    else
      resetprop -n "$property" "$original" || restored=0
    fi
  done < "$backup"
  properties_match "$backup" || restored=0
  log -p e -t OriginHDRFix "event=property_sync_failed pid=$current_pid restored=$restored"
}

finish_refresh() {
  refresh_status=$?
  trap - EXIT
  if [ "$refresh_status" -ne 0 ] && [ "$properties_changed" -eq 1 ]; then
    restore_properties
  fi
  rm -f "$backup"
  exit "$refresh_status"
}
trap finish_refresh EXIT

if [ "$operation" = enable ]; then
  if ! register_restore_script; then
    log -p e -t OriginHDRFix "event=restart_skipped reason=restore_script_failed"
    exit 1
  fi
else
  # The unhooked vendor service will republish the values from the stock dictionary.
  framework_stopped || exit 1
  properties_changed=1
  if ! clear_hdr_properties; then
    log -p e -t OriginHDRFix "event=restore_failed reason=property_delete_failed"
    exit 1
  fi
fi

framework_stopped || exit 1
previous_pid=$(pidof vendor.vivo.hardware.configstore@1.0-service)
previous_start=$(process_start "$previous_pid")
started_ms=$(boot_millis) || exit 1
[ -n "$started_ms" ] || exit 1
previous_ready=$(getprop vendor.vivoconfigstore.ready "$missing") || exit 1
framework_stopped || exit 1
properties_changed=1
if ! resetprop -n vendor.vivoconfigstore.ready false \
    || [ "$(getprop vendor.vivoconfigstore.ready)" != false ] \
    || ! setprop ctl.restart vivo-configstore-hal-1-0; then
  restore_readiness || log -p e -t OriginHDRFix "event=property_sync_failed reason=ready_rollback_failed"
  log -p e -t OriginHDRFix "event=restart_failed previous_pid=$previous_pid"
  exit 1
fi
log -p i -t OriginHDRFix "event=restart_requested previous_pid=$previous_pid operation=$operation"

deadline_ms=$((started_ms + 5000))
verified=0
while [ "$(boot_millis)" -lt "$deadline_ms" ]; do
  current_pid=$(pidof vendor.vivo.hardware.configstore@1.0-service)
  current_start=$(process_start "$current_pid")
  if [ -n "$current_start" ]; then
    framework_stopped || exit 1
    hook_state=ready
    [ "$operation" = restore ] || hook_state=$(hook_result)
    if [ "$hook_state" = failed ]; then
      log -p e -t OriginHDRFix "event=restart_failed pid=$current_pid reason=hook_or_override_failed"
      exit 1
    fi
    if [ "$hook_state" = ready ] && service_ready; then
      verified=1
      break
    fi
  fi
  framework_stopped || exit 1
  sleep 0.1
done
if [ "$verified" -ne 1 ]; then
  log -p e -t OriginHDRFix "event=restart_failed pid=$current_pid reason=init_timeout"
  exit 1
fi

framework_stopped || exit 1
if [ "$operation" = enable ]; then
  if ! resetprop -n --file "$MODDIR/hdr.prop" || ! properties_match "$MODDIR/hdr.prop" \
      || ! service_ready || ! framework_stopped; then
    exit 1
  fi
  properties_changed=0
  log -p i -t OriginHDRFix "event=boot_ready pid=$current_pid props_synced=1"
else
  grep -q 'liboriginhdrfix[.]so' "/proc/$current_pid/maps"
  if [ "$?" -ne 1 ] || ! service_ready || ! framework_stopped; then
    log -p e -t OriginHDRFix "event=restart_failed pid=$current_pid reason=hook_still_loaded_or_maps_unreadable"
    exit 1
  fi
  properties_changed=0
  if ! rm -f "$restore_script"; then
    log -p e -t OriginHDRFix "event=restore_failed reason=restore_script_cleanup_failed"
    exit 1
  fi
  log -p i -t OriginHDRFix "event=restore_ready pid=$current_pid props_reloaded=1"
fi
