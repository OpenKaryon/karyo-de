cmake_minimum_required(VERSION 3.21)
project(KaryoDesktopRuntimeTest LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_AUTOMOC ON)
include(GNUInstallDirs)
include(CTest)
find_package(Qt6 6.4 REQUIRED COMPONENTS Widgets Test)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
get_filename_component(PROJECT_SOURCE_DIR "${CMAKE_CURRENT_LIST_DIR}/../.." ABSOLUTE)
include(${PROJECT_SOURCE_DIR}/cmake/DesktopSpaces.cmake)
add_executable(karyo-temporary-desktop-test ${PROJECT_SOURCE_DIR}/tests/temporarydesktoptest.cpp)
target_link_libraries(karyo-temporary-desktop-test PRIVATE karyo-desktop-spaces Qt6::Test)
add_executable(karyo-desktop-spaces-probe ${PROJECT_SOURCE_DIR}/tests/desktopspacesprobe.cpp)
target_link_libraries(karyo-desktop-spaces-probe PRIVATE karyo-desktop-spaces)
add_test(NAME desktops-native-temporary COMMAND ${Python3_EXECUTABLE}
    ${PROJECT_SOURCE_DIR}/tests/native_temporary_desktop.py $<TARGET_FILE:karyo-temporary-desktop-test>
    ${CMAKE_CURRENT_BINARY_DIR}/temporary-desktop-proof)
add_test(NAME desktops-native-window-groups COMMAND ${Python3_EXECUTABLE}
    ${PROJECT_SOURCE_DIR}/tests/native_desktop_spaces.py $<TARGET_FILE:karyo-desktop-spaces-probe>
    ${CMAKE_CURRENT_BINARY_DIR}/desktop-spaces-native-proof)
set_tests_properties(desktops-native-temporary desktops-native-window-groups PROPERTIES TIMEOUT 90)
