// SPDX-License-Identifier: GPL-3.0-only
#pragma once

struct IniParser {
    using Load = void* (*)(const char*);
    Load load = nullptr;
    const char* (*get_string)(const void*, const char*, const char*) = nullptr;
    int (*set)(void*, const char*, const char*) = nullptr;
    void (*free_dict)(void*) = nullptr;
    int (*find_entry)(const void*, const char*) = nullptr;
};
