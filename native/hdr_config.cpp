// SPDX-License-Identifier: GPL-3.0-only
#include "hdr_config.h"

#include <string.h>

namespace {
constexpr char kSection[] = "vivo.hardware.display.xdr";
struct HdrOverride {
    const char* key;
    const char* enabled;
};
constexpr HdrOverride kOverrides[] = {
    {"vivo.hardware.display.xdr:hdrui", "true"},
    {"vivo.hardware.display.xdr:ultrahdr", "true"},
    {"vivo.hardware.display.xdr:is_support_zygote", "1"},
};

bool HdrEnabled(const IniParser& parser, const void* dictionary) {
    for (const auto& setting : kOverrides) {
        const char* attribute = parser.get_string(dictionary, setting.key, nullptr);
        if (!attribute || strcmp(attribute, setting.enabled) != 0) return false;
    }
    return true;
}

bool EnableHdr(const IniParser& parser, void* dictionary) {
    for (const auto& setting : kOverrides) {
        if (parser.set(dictionary, setting.key, setting.enabled) != 0) return false;
    }
    // This vendor parser can return zero even when allocating a value failed.
    return HdrEnabled(parser, dictionary);
}
}  // namespace

HdrPatch PatchHdrConfig(const IniParser& parser, const char* path, void* original) {
    if (!original) return {nullptr, "original_parse_failed"};
    if (!parser.find_entry(original, kSection)) return {original, "missing_section"};
    if (HdrEnabled(parser, original)) return {original, "already_enabled"};

    // Keep an untouched dictionary: a failed setter may already have destroyed an old value.
    void* candidate = parser.load(path);
    if (!candidate) return {original, "candidate_parse_failed"};
    if (!parser.find_entry(candidate, kSection) || !EnableHdr(parser, candidate)) {
        parser.free_dict(candidate);
        return {original, "candidate_rejected"};
    }
    parser.free_dict(original);
    return {candidate, "applied"};
}
