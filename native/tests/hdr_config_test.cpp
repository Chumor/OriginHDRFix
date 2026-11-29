// SPDX-License-Identifier: GPL-3.0-only
#include "../hdr_config.h"

#include <cstdio>
#include <cstdlib>
#include <map>
#include <optional>
#include <string>

namespace {
constexpr char kPath[] = "/vendor/etc/vivo_config.ini";
constexpr char kSection[] = "vivo.hardware.display.xdr";
constexpr char kHdrUi[] = "vivo.hardware.display.xdr:hdrui";
constexpr char kUltraHdr[] = "vivo.hardware.display.xdr:ultrahdr";
constexpr char kZygote[] = "vivo.hardware.display.xdr:is_support_zygote";
using Entries = std::map<std::string, std::optional<std::string>>;

void Require(bool satisfied, const char* explanation) {
    if (satisfied) return;
    std::fprintf(stderr, "FAIL: %s\n", explanation);
    std::abort();
}

struct Dictionary {
    Entries entries;
    bool released = false;
};

struct VendorParser {
    Dictionary original{{
        {kSection, std::nullopt},
        {kHdrUi, "false"},
        {kUltraHdr, "false"},
        {kZygote, "0"},
        {"vivo.hardware.display.xdr:version", "v2.0"},
        {"vivo.hardware.display.xdr:xdr_switch_time", "1500"},
        {"vivo.hardware.display.xdr_video:app_hdr", "false"},
    }};
    Dictionary candidate{original.entries};
    bool candidate_parse_fails = false;
    unsigned fail_set_call = 0;
    unsigned null_set_call = 0;
    unsigned load_calls = 0;
    unsigned set_calls = 0;
    static VendorParser* active;

    IniParser Boundary() {
        active = this;
        return {Load, GetString, Set, FreeDictionary, FindEntry};
    }

    static void* Load(const char* path) {
        Require(path && std::string(path) == kPath, "candidate must use the original config path");
        ++active->load_calls;
        return active->candidate_parse_fails ? nullptr : &active->candidate;
    }

    static const char* GetString(const void* pointer, const char* key, const char* fallback) {
        const auto& dictionary = *static_cast<const Dictionary*>(pointer);
        Require(!dictionary.released, "parser must not read a freed dictionary");
        const auto entry = dictionary.entries.find(key);
        if (entry == dictionary.entries.end()) return fallback;
        return entry->second ? entry->second->c_str() : nullptr;
    }

    static int Set(void* pointer, const char* key, const char* enabled) {
        auto& dictionary = *static_cast<Dictionary*>(pointer);
        Require(!dictionary.released, "parser must not modify a freed dictionary");
        ++active->set_calls;
        // The vendor setter can lose an old value before allocation fails.
        if (active->set_calls == active->fail_set_call) {
            dictionary.entries[key] = std::nullopt;
            return -1;
        }
        dictionary.entries[key] = active->set_calls == active->null_set_call
                ? std::nullopt : std::optional<std::string>(enabled);
        return 0;
    }

    static void FreeDictionary(void* pointer) {
        auto& dictionary = *static_cast<Dictionary*>(pointer);
        Require(!dictionary.released, "a dictionary must not be freed twice");
        dictionary.released = true;
    }

    static int FindEntry(const void* pointer, const char* key) {
        const auto& dictionary = *static_cast<const Dictionary*>(pointer);
        Require(!dictionary.released, "parser must not query a freed dictionary");
        return dictionary.entries.count(key) != 0;
    }
};

VendorParser* VendorParser::active = nullptr;

void AllOverridesCommitWithoutChangingOtherSettings() {
    for (const bool ultra_hdr_missing : {false, true}) {
        VendorParser vendor;
        if (ultra_hdr_missing) {
            vendor.original.entries.erase(kUltraHdr);
            vendor.candidate.entries.erase(kUltraHdr);
        }
        Entries expected = vendor.original.entries;
        expected[kHdrUi] = "true";
        expected[kUltraHdr] = "true";
        expected[kZygote] = "1";
        const HdrPatch patched = PatchHdrConfig(vendor.Boundary(), kPath, &vendor.original);
        Require(patched.dictionary == &vendor.candidate, "successful patch must return the candidate");
        Require(vendor.candidate.entries == expected, "only the three HDR keys may change");
        Require(vendor.original.released, "successful replacement must release the original");
        Require(!vendor.candidate.released, "caller must retain ownership of the replacement");
    }
}

void CandidateParseFailureKeepsOriginal() {
    VendorParser vendor;
    vendor.candidate_parse_fails = true;
    const Entries expected = vendor.original.entries;
    const HdrPatch patched = PatchHdrConfig(vendor.Boundary(), kPath, &vendor.original);
    Require(patched.dictionary == &vendor.original, "parse failure must return the original");
    Require(vendor.original.entries == expected && !vendor.original.released,
            "parse failure must leave the original usable and unchanged");
    Require(!vendor.candidate.released, "failed parsing did not produce a dictionary to release");
}

void PartialSetterFailuresCannotEscapeToCaller() {
    for (const unsigned failed_call : {1u, 2u, 3u}) {
        for (const bool silent_failure : {false, true}) {
            VendorParser vendor;
            if (silent_failure) vendor.null_set_call = failed_call;
            else vendor.fail_set_call = failed_call;
            const Entries expected = vendor.original.entries;
            const HdrPatch patched = PatchHdrConfig(vendor.Boundary(), kPath, &vendor.original);
            Require(patched.dictionary == &vendor.original, "a failed setting must reject the entire candidate");
            Require(vendor.original.entries == expected && !vendor.original.released,
                    "partial mutation must never affect the original dictionary");
            Require(vendor.candidate.released, "rejected candidate must be released");
        }
    }
}

void MissingSectionsNeverCreateANewFeature() {
    for (const bool missing_from_original : {false, true}) {
        VendorParser vendor;
        if (missing_from_original) vendor.original.entries.erase(kSection);
        else vendor.candidate.entries.erase(kSection);
        const Entries expected = vendor.original.entries;
        const HdrPatch patched = PatchHdrConfig(vendor.Boundary(), kPath, &vendor.original);
        Require(patched.dictionary == &vendor.original, "missing XDR section must preserve the original");
        Require(vendor.original.entries == expected && !vendor.original.released,
                "unsupported configuration must remain unchanged and owned by the caller");
        Require(vendor.candidate.released == !missing_from_original,
                "only an allocated, rejected candidate should be released");
    }
}

void OriginalParseFailureIsPreserved() {
    VendorParser vendor;
    const HdrPatch patched = PatchHdrConfig(vendor.Boundary(), kPath, nullptr);
    Require(patched.dictionary == nullptr, "original parse failure must remain a failure");
    Require(vendor.load_calls == 0 && vendor.set_calls == 0,
            "original failure must not trigger a replacement parse or mutations");
    Require(!vendor.original.released && !vendor.candidate.released,
            "original failure has no dictionary to release");
}

void AlreadyEnabledConfigIsReused() {
    VendorParser vendor;
    vendor.original.entries[kHdrUi] = "true";
    vendor.original.entries[kUltraHdr] = "true";
    vendor.original.entries[kZygote] = "1";
    const Entries expected = vendor.original.entries;
    const HdrPatch patched = PatchHdrConfig(vendor.Boundary(), kPath, &vendor.original);
    Require(patched.dictionary == &vendor.original, "enabled configuration should be reused");
    Require(vendor.original.entries == expected && !vendor.original.released,
            "reused dictionary must remain unchanged and caller-owned");
    Require(vendor.load_calls == 0 && vendor.set_calls == 0,
            "enabled configuration should not allocate or mutate a candidate");
}
}  // namespace

int main() {
    AllOverridesCommitWithoutChangingOtherSettings();
    CandidateParseFailureKeepsOriginal();
    PartialSetterFailuresCannotEscapeToCaller();
    MissingSectionsNeverCreateANewFeature();
    OriginalParseFailureIsPreserved();
    AlreadyEnabledConfigIsReused();
    std::puts("HDR configuration regression checks passed.");
}
