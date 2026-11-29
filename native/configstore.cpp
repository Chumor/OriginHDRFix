// SPDX-License-Identifier: GPL-3.0-only
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "ini_parser.h"
#include "zn_api_v3.h"
#include "hdr_config.h"

#include <android/log.h>
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/mman.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

namespace {
constexpr char kProcess[] = "/vendor/bin/hw/vendor.vivo.hardware.configstore@1.0-service";
constexpr char kConfig[] = "/vendor/etc/vivo_config.ini";
constexpr char kTag[] = "OriginHDRFix";
IniParser g_parser;
IniParser::Load g_original_load = nullptr;
uint32_t g_reads = 0;
bool g_started = false;
bool g_hook_ready = false;
int g_status_fd = -1;

struct ParserSymbols {
    void* caller_base = nullptr;
    IniParser parser;
};

int64_t BootMillis() {
    timespec now{};
    if (clock_gettime(CLOCK_BOOTTIME, &now) != 0) return -1;
    return int64_t(now.tv_sec) * 1000 + now.tv_nsec / 1000000;
}

int CreateStatusFile(const char* status, size_t length) {
    const int fd = memfd_create("originhdrfix-status", MFD_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t written;
    do {
        written = write(fd, status, length);
    } while (written < 0 && errno == EINTR);
    if (written == ssize_t(length)) return fd;
    close(fd);
    return -1;
}

void PublishHookStatus(const HdrPatch& patch) {
    const bool enabled = patch.dictionary &&
            (strcmp(patch.outcome, "applied") == 0 || strcmp(patch.outcome, "already_enabled") == 0);
    char status[80];
    const int length = snprintf(status, sizeof(status), "%d %" PRId64 " %s\n",
            getpid(), BootMillis(), enabled ? "ready" : "failed");
    const int fd = length > 0 && size_t(length) < sizeof(status)
            ? CreateStatusFile(status, size_t(length)) : -1;
    if (fd < 0) {
        __android_log_print(ANDROID_LOG_ERROR, kTag,
                "event=status_failed pid=%d reason=memfd_publish_failed", getpid());
    }
    const int previous = __atomic_exchange_n(&g_status_fd, fd, __ATOMIC_ACQ_REL);
    if (previous >= 0) close(previous);
}

bool IsConfigStore() {
    char executable[sizeof(kProcess) + 1]{};
    const ssize_t length = readlink("/proc/self/exe", executable, sizeof(executable) - 1);
    return length == ssize_t(sizeof(kProcess) - 1)
            && strcmp(executable, kProcess) == 0 && getuid() == 1000;
}

const char* ConfigAttribute(const void* dictionary, const char* key) {
    const char* attribute = g_parser.get_string(dictionary, key, "<missing>");
    return attribute ? attribute : "<null>";
}

void LogParsedConfig(const void* dictionary, uint32_t read, const char* outcome) {
    if (!dictionary) {
        __android_log_print(ANDROID_LOG_ERROR, kTag,
                "event=config_read_end pid=%d boot_ms=%" PRId64 " read=%u parsed=0 override=%s",
                getpid(), BootMillis(), read, outcome);
        return;
    }
    __android_log_print(ANDROID_LOG_INFO, kTag,
            "event=config_read_end pid=%d boot_ms=%" PRId64
            " read=%u parsed=1 override=%s hdrui=%.32s ultrahdr=%.32s is_support_zygote=%.32s",
            getpid(), BootMillis(), read, outcome,
            ConfigAttribute(dictionary, "vivo.hardware.display.xdr:hdrui"),
            ConfigAttribute(dictionary, "vivo.hardware.display.xdr:ultrahdr"),
            ConfigAttribute(dictionary, "vivo.hardware.display.xdr:is_support_zygote"));
}

void* EnableConfigHdr(const char* path, void* dictionary, uint32_t read) {
    IniParser parser = g_parser;
    parser.load = __atomic_load_n(&g_original_load, __ATOMIC_ACQUIRE);
    const HdrPatch patch = PatchHdrConfig(parser, path, dictionary);
    if (dictionary && strcmp(patch.outcome, "applied") != 0 && strcmp(patch.outcome, "already_enabled") != 0) {
        __android_log_print(ANDROID_LOG_ERROR, kTag,
                "event=override_failed pid=%d read=%u reason=%s", getpid(), read, patch.outcome);
    }
    PublishHookStatus(patch);
    LogParsedConfig(patch.dictionary, read, patch.outcome);
    return patch.dictionary;
}

void* ReadConfig(const char* path) {
    const bool ready = __atomic_load_n(&g_hook_ready, __ATOMIC_ACQUIRE);
    const auto original = __atomic_load_n(&g_original_load, __ATOMIC_ACQUIRE);
    if (!ready || !path || strcmp(path, kConfig) != 0) return original(path);
    const int caller_errno = errno;
    const uint32_t read = __atomic_add_fetch(&g_reads, 1u, __ATOMIC_RELAXED);
    __android_log_print(ANDROID_LOG_INFO, kTag,
            "event=config_read_begin pid=%d boot_ms=%" PRId64 " read=%u path=%s",
            getpid(), BootMillis(), read, path);
    errno = caller_errno;
    void* dictionary = original(path);
    const int parser_errno = errno;
    dictionary = EnableConfigHdr(path, dictionary, read);
    errno = parser_errno;
    return dictionary;
}

void* ResolveParserSymbol(const ZygiskNextAPI& api, ZnSymbolResolver* resolver, const char* symbol) {
    void* address = api.symbolLookup(resolver, symbol, false, nullptr);
    if (!address) {
        __android_log_print(ANDROID_LOG_ERROR, kTag,
                "event=install_failed pid=%d reason=symbol_missing library=libiniparser.so symbol=%s",
                getpid(), symbol);
    }
    return address;
}

IniParser ResolveParserAPI(const ZygiskNextAPI& api, ZnSymbolResolver* resolver) {
    IniParser parser;
    parser.load = reinterpret_cast<IniParser::Load>(
            ResolveParserSymbol(api, resolver, "iniparser_load"));
    parser.get_string = reinterpret_cast<decltype(parser.get_string)>(
            ResolveParserSymbol(api, resolver, "iniparser_getstring"));
    parser.set = reinterpret_cast<decltype(parser.set)>(
            ResolveParserSymbol(api, resolver, "iniparser_set"));
    parser.free_dict = reinterpret_cast<decltype(parser.free_dict)>(
            ResolveParserSymbol(api, resolver, "iniparser_freedict"));
    parser.find_entry = reinterpret_cast<decltype(parser.find_entry)>(
            ResolveParserSymbol(api, resolver, "iniparser_find_entry"));
    return parser;
}

ParserSymbols ResolveParser(const ZygiskNextAPI& api) {
    ZnSymbolResolver* caller = api.newSymbolResolver("libconfigstoreutils.so", nullptr);
    if (!caller) {
        __android_log_print(ANDROID_LOG_ERROR, kTag,
                "event=install_failed pid=%d reason=resolver_failed library=libconfigstoreutils.so", getpid());
        return {};
    }
    ZnSymbolResolver* parser = api.newSymbolResolver("libiniparser.so", nullptr);
    if (!parser) {
        __android_log_print(ANDROID_LOG_ERROR, kTag,
                "event=install_failed pid=%d reason=resolver_failed library=libiniparser.so", getpid());
        api.freeSymbolResolver(caller);
        return {};
    }
    const ParserSymbols symbols{api.getBaseAddress(caller), ResolveParserAPI(api, parser)};
    if (!symbols.caller_base) {
        __android_log_print(ANDROID_LOG_ERROR, kTag,
                "event=install_failed pid=%d reason=base_address_missing library=libconfigstoreutils.so", getpid());
    }
    api.freeSymbolResolver(parser);
    api.freeSymbolResolver(caller);
    return symbols;
}

bool ParserAvailable(const ParserSymbols& symbols) {
    const auto& parser = symbols.parser;
    if (!symbols.caller_base || !parser.load || !parser.get_string) return false;
    if (!parser.set || !parser.free_dict || !parser.find_entry) return false;
    return true;
}

void InstallHook(const ZygiskNextAPI& api, const ParserSymbols& symbols) {
    g_parser = symbols.parser;
    // A call entering during installation must still be able to parse normally.
    __atomic_store_n(&g_original_load, g_parser.load, __ATOMIC_RELEASE);
    void* previous = nullptr;
    const int status = api.pltHook(symbols.caller_base, "iniparser_load",
            reinterpret_cast<void*>(ReadConfig), &previous);
    if (status != 0 || !previous || previous == reinterpret_cast<void*>(ReadConfig)) {
        __android_log_print(ANDROID_LOG_ERROR, kTag,
                "event=install_failed pid=%d reason=plt_hook_failed"
                " library=libconfigstoreutils.so symbol=iniparser_load status=%d backup_valid=%d",
                getpid(), status, previous && previous != reinterpret_cast<void*>(ReadConfig));
        return;
    }
    __atomic_store_n(&g_original_load, reinterpret_cast<IniParser::Load>(previous), __ATOMIC_RELEASE);
    __atomic_store_n(&g_hook_ready, true, __ATOMIC_RELEASE);
    __android_log_print(ANDROID_LOG_INFO, kTag,
            "event=hook_installed pid=%d boot_ms=%" PRId64 " symbol=iniparser_load",
            getpid(), BootMillis());
}

void OnModuleLoaded(void*, const ZygiskNextAPI* api) {
    if (__atomic_exchange_n(&g_started, true, __ATOMIC_ACQ_REL)) return;
    __android_log_print(ANDROID_LOG_INFO, kTag,
            "event=module_loaded pid=%d uid=%u boot_ms=%" PRId64 " api=3",
            getpid(), unsigned(getuid()), BootMillis());
    if (!IsConfigStore() || !api || !api->pltHook || !api->newSymbolResolver
            || !api->freeSymbolResolver || !api->getBaseAddress || !api->symbolLookup) {
        __android_log_print(ANDROID_LOG_ERROR, kTag, "event=install_failed pid=%d reason=process_or_api", getpid());
        return;
    }
    const ParserSymbols symbols = ResolveParser(*api);
    if (!ParserAvailable(symbols)) return;
    InstallHook(*api, symbols);
}
}  // namespace

extern "C" {
__attribute__((visibility("default"), used))
ZygiskNextModule zn_module = {3, OnModuleLoaded};
}
