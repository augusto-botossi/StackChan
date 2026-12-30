# The following five lines of boilerplate have to be in your project's
# CMakeLists in this exact order for cmake to work correctly
cmake_minimum_required(VERSION 3.16)

# Keep compiler and linker arguments below Windows command-line limits.
if(CMAKE_GENERATOR MATCHES "^Ninja")
    set(CMAKE_NINJA_FORCE_RESPONSE_FILE TRUE CACHE INTERNAL "Use Ninja response files")
endif()

set(PROJECT_VER "1.6.2.15")
# The way back: idf.py -DBECKY_DIP_UNDO=1 builds the same firmware, but it gives the power chip its switch-off at low converter
# voltage back (BECKY_IGNORE_SHORT_DIPS in main/hal/board/power_live.h). Older firmware does not touch that setting.
if(BECKY_DIP_UNDO)
    set(PROJECT_VER "1.6.2.15.1")
    add_definitions(-DBECKY_IGNORE_SHORT_DIPS=0)
endif()
# Without the low-load mode on battery (main/hal/board/load_control.h): idf.py -DBECKY_NO_LOW_LOAD=1
if(BECKY_NO_LOW_LOAD)
    set(PROJECT_VER "${PROJECT_VER}.2")
    add_definitions(-DBECKY_LOW_LOAD=0)
endif()
add_definitions(-DFIRMWARE_VERSION=\"${PROJECT_VER}\")

# Add this line to disable the specific warning
add_compile_options(-Wno-missing-field-initializers)

# Auto-load a local sdkconfig overlay (git-ignored) when present. Lets
# self-hosted / custom deployments pin CONFIG_STACKCHAN_SERVER_URL,
# CONFIG_OTA_URL, etc. without touching committed defaults.
# Manual equivalent: SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.defaults.local" idf.py build
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/sdkconfig.defaults.local")
    set(SDKCONFIG_DEFAULTS
        "${CMAKE_CURRENT_SOURCE_DIR}/sdkconfig.defaults;${CMAKE_CURRENT_SOURCE_DIR}/sdkconfig.defaults.local"
        CACHE STRING "ESP-IDF sdkconfig default files (auto-extended with local overlay)" FORCE)
    message(STATUS "StackChan: detected sdkconfig.defaults.local, applying overlay")
endif()

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(stack-chan)
