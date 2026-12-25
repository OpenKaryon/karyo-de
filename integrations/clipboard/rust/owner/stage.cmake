# SPDX-License-Identifier: GPL-3.0-or-later
# Makes STAGE an exact copy of the files in SOURCE that Cargo needs. Cargo writes
# a lock file next to the manifest and therefore cannot work in a read-only tree.
#
#   cmake -DSOURCE=<this directory> -DSTAGE=<build directory> -P stage.cmake
cmake_minimum_required(VERSION 3.21)

file(GLOB_RECURSE inputs RELATIVE "${SOURCE}" "${SOURCE}/src/*.rs")
list(APPEND inputs Cargo.toml)

# The crate must not compile with a module that the source no longer has.
file(GLOB_RECURSE staged RELATIVE "${STAGE}" "${STAGE}/*")
foreach(path IN LISTS staged)
    if(NOT path IN_LIST inputs AND NOT path STREQUAL "Cargo.lock")
        file(REMOVE "${STAGE}/${path}")
    endif()
endforeach()

# This compares contents, since a changed file can have an old time. An unchanged
# copy keeps its own time, from which Cargo knows that nothing has to be built.
foreach(path IN LISTS inputs)
    configure_file("${SOURCE}/${path}" "${STAGE}/${path}" COPYONLY)
endforeach()
