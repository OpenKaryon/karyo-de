cmake_minimum_required(VERSION 3.21)
project(KaryoProfileAccounts VERSION 0.1.3 LANGUAGES NONE)
# The accounts helpers use Python and native account tools, independently of Qt.
# Cargo builds the two Rust programs, so CMake itself needs no language.
include(GNUInstallDirs)
include(CTest)
include(../cmake/Profiles.cmake)
