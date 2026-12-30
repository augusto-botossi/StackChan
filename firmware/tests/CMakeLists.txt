cmake_minimum_required(VERSION 3.16)

project(stackchan_firmware_tests LANGUAGES CXX)

enable_testing()

add_executable(motion_math_test
    motion_math_test.cpp
    ../main/stackchan/motion/motion_math.cpp
)

target_include_directories(motion_math_test PRIVATE
    ../main
)

target_compile_features(motion_math_test PRIVATE cxx_std_17)

add_test(NAME motion_math_test COMMAND $<TARGET_FILE:motion_math_test>)

add_executable(reply_audio_metrics_test reply_audio_metrics_test.cpp)
target_include_directories(reply_audio_metrics_test PRIVATE ../main)
target_compile_features(reply_audio_metrics_test PRIVATE cxx_std_17)
add_test(NAME reply_audio_metrics_test COMMAND $<TARGET_FILE:reply_audio_metrics_test>)

add_executable(mic_preroll_test mic_preroll_test.cpp)
target_include_directories(mic_preroll_test PRIVATE ../main)
target_compile_features(mic_preroll_test PRIVATE cxx_std_17)
add_test(NAME mic_preroll_test COMMAND $<TARGET_FILE:mic_preroll_test>)

add_executable(link_log_test link_log_test.cpp)
target_include_directories(link_log_test PRIVATE ../main)
target_compile_features(link_log_test PRIVATE cxx_std_17)
add_test(NAME link_log_test COMMAND $<TARGET_FILE:link_log_test>)

add_executable(power_log_test power_log_test.cpp)
target_include_directories(power_log_test PRIVATE ../main)
target_compile_features(power_log_test PRIVATE cxx_std_17)
add_test(NAME power_log_test COMMAND $<TARGET_FILE:power_log_test>)

add_executable(power_live_test power_live_test.cpp)
target_include_directories(power_live_test PRIVATE ../main)
target_compile_features(power_live_test PRIVATE cxx_std_17)
add_test(NAME power_live_test COMMAND $<TARGET_FILE:power_live_test>)

add_executable(load_test_test load_test_test.cpp)
target_include_directories(load_test_test PRIVATE ../main)
target_compile_features(load_test_test PRIVATE cxx_std_17)
add_test(NAME load_test_test COMMAND $<TARGET_FILE:load_test_test>)
