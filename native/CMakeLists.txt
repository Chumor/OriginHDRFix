cmake_minimum_required(VERSION 3.22)
project(originhdrfix LANGUAGES CXX)

if(NOT ANDROID OR NOT ANDROID_ABI STREQUAL "arm64-v8a")
    message(FATAL_ERROR "OriginHDRFix requires the arm64 Android NDK")
endif()

add_library(originhdrfix SHARED configstore.cpp hdr_config.cpp)
target_compile_features(originhdrfix PRIVATE cxx_std_17)
target_compile_options(originhdrfix PRIVATE
    -Wall -Wextra -Werror -fno-exceptions -fno-rtti
    -fno-threadsafe-statics -fvisibility=hidden -fvisibility-inlines-hidden
    -mbranch-protection=standard)
target_link_options(originhdrfix PRIVATE
    "-Wl,--version-script=${CMAKE_CURRENT_SOURCE_DIR}/exports.map"
    -Wl,--no-undefined -Wl,-z,relro -Wl,-z,now -Wl,-z,max-page-size=16384)
target_link_libraries(originhdrfix PRIVATE log)
