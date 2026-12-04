cmake_minimum_required(VERSION 3.20)
project(AuraWhisperBridge LANGUAGES CXX)

# Aura builds the upstream engine statically into this small C ABI bridge. The app then loads
# one self-contained dylib, so end users do not need Homebrew or a separately installed library.
set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
set(WHISPER_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(WHISPER_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(WHISPER_BUILD_SERVER OFF CACHE BOOL "" FORCE)
set(WHISPER_CURL OFF CACHE BOOL "" FORCE)
set(GGML_METAL ON CACHE BOOL "" FORCE)
set(GGML_METAL_EMBED_LIBRARY ON CACHE BOOL "" FORCE)

add_subdirectory(${CMAKE_CURRENT_LIST_DIR}/../WhisperCpp whispercpp)

add_library(aura_whisper_bridge SHARED aura_whisper_bridge.cpp)
target_include_directories(aura_whisper_bridge PRIVATE ${CMAKE_CURRENT_LIST_DIR}/../WhisperCpp/include)
target_compile_features(aura_whisper_bridge PRIVATE cxx_std_11)
target_link_libraries(aura_whisper_bridge PRIVATE whisper)
set_target_properties(aura_whisper_bridge PROPERTIES
    OUTPUT_NAME aura_whisper_bridge
    INSTALL_NAME_DIR "@rpath"
)
