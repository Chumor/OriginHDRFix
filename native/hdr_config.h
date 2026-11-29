// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "ini_parser.h"

struct HdrPatch {
    void* dictionary;
    const char* outcome;
};

// On success the candidate replaces the original; on failure the original stays owned by the caller.
HdrPatch PatchHdrConfig(const IniParser& parser, const char* path, void* original);
