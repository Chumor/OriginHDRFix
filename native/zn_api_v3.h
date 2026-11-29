// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <stddef.h>

// API 3 declarations from HyperHDRFix, commit 20109a416fdbf7a8aa4ccbe04707bc726b13f93e:
// https://github.com/wxxsfxyzm/HyperHDRFix/blob/20109a416fdbf7a8aa4ccbe04707bc726b13f93e/native/surfaceflinger/zn_api_v3.h
// Keep the API 3 layout; the installed framework need not expose the API 4 tail.
struct ZnSymbolResolver;
struct ZygiskNextAPI {
    int (*pltHook)(void*, const char*, void*, void**);
    int (*inlineHook)(void*, void*, void**);
    int (*inlineUnhook)(void*);
    ZnSymbolResolver* (*newSymbolResolver)(const char*, void*);
    void (*freeSymbolResolver)(ZnSymbolResolver*);
    void* (*getBaseAddress)(ZnSymbolResolver*);
    void* (*symbolLookup)(ZnSymbolResolver*, const char*, bool, size_t*);
    void (*forEachSymbols)(ZnSymbolResolver*, bool (*)(const char*, void*, size_t, void*), void*);
    int (*connectCompanion)(void*);
};
struct ZygiskNextModule {
    int target_api_version;
    void (*onModuleLoaded)(void*, const ZygiskNextAPI*);
};
static_assert(sizeof(ZygiskNextAPI) == 9 * sizeof(void*));
