# SPDX-License-Identifier: GPL-3.0-or-later
# Builds and installs karyo-workspace-context from its Rust source. A build that
# cannot succeed stops with an error and leaves nothing to install.
#
# cmake/Profiles.cmake includes this file and selects KARYO_CARGO and
# KARYO_CARGO_HOME. See profiles/rust/context/README.md.

# Cargo works on a copy of the crate. Its lock file and all of its output stay in
# the build tree, and the source tree can be read-only.
set(KARYO_CONTEXT_SOURCE "${CMAKE_CURRENT_LIST_DIR}/rust/context")
set(KARYO_CONTEXT_BUILD "${CMAKE_CURRENT_BINARY_DIR}/context-rust")
set(KARYO_CONTEXT_STAGE "${KARYO_CONTEXT_BUILD}/source")
set(KARYO_CONTEXT_COMMAND "${KARYO_CONTEXT_BUILD}/target/release/karyo-workspace-context")
set(KARYO_CONTEXT_FIXTURE "${KARYO_CONTEXT_BUILD}/target/release/examples/context_fixture")
set(KARYO_CONTEXT_CARGO "${CMAKE_COMMAND}" -E env "CARGO_HOME=${KARYO_CARGO_HOME}"
    "CARGO_TARGET_DIR=${KARYO_CONTEXT_BUILD}/target" "${KARYO_CARGO}")
set(KARYO_CONTEXT_MANIFEST --manifest-path "${KARYO_CONTEXT_STAGE}/Cargo.toml")
set(KARYO_CONTEXT_PROGRAMS --bin karyo-workspace-context)
if(BUILD_TESTING)
    list(APPEND KARYO_CONTEXT_PROGRAMS --example context_fixture)
endif()

# Every build takes all steps, because only Cargo knows whether something changed.
# The old programs go first, so that a failure leaves nothing to install or test.
# Cargo puts them back without compiling if they are still up to date. The lock
# file is resolved again, since the installed crates can change between builds.
add_custom_target(karyo-workspace-context-rust ALL
    COMMAND "${CMAKE_COMMAND}" -E rm -f "${KARYO_CONTEXT_COMMAND}" "${KARYO_CONTEXT_FIXTURE}"
    COMMAND "${CMAKE_COMMAND}" "-DSOURCE=${KARYO_CONTEXT_SOURCE}" "-DSTAGE=${KARYO_CONTEXT_STAGE}"
        -P "${KARYO_CONTEXT_SOURCE}/stage.cmake"
    COMMAND ${KARYO_CONTEXT_CARGO} generate-lockfile --offline ${KARYO_CONTEXT_MANIFEST}
    COMMAND ${KARYO_CONTEXT_CARGO} build --release --offline --locked ${KARYO_CONTEXT_PROGRAMS}
        ${KARYO_CONTEXT_MANIFEST}
    COMMENT "Building karyo-workspace-context with Cargo" VERBATIM)
set_property(DIRECTORY APPEND PROPERTY ADDITIONAL_CLEAN_FILES "${KARYO_CONTEXT_BUILD}")
install(PROGRAMS "${KARYO_CONTEXT_COMMAND}"
    DESTINATION ${CMAKE_INSTALL_BINDIR} COMPONENT profile-accounts-runtime)

if(BUILD_TESTING)
    find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
    add_test(NAME profile-context-rust
        COMMAND ${KARYO_CONTEXT_CARGO} test --offline --locked ${KARYO_CONTEXT_MANIFEST})
    set_tests_properties(profile-context-rust PROPERTIES TIMEOUT 600)
    # The reference is a small one in the tests, on the metadata helpers in Python.
    add_test(NAME profile-context-reference COMMAND ${Python3_EXECUTABLE} -B -m unittest discover
        -s "${CMAKE_CURRENT_LIST_DIR}/tests" -p "test_rust_context*.py" -v)
    set_tests_properties(profile-context-reference PROPERTIES TIMEOUT 120)
    set_property(TEST profile-context-reference PROPERTY ENVIRONMENT
        "KARYO_RUST_CONTEXT=${KARYO_CONTEXT_COMMAND}"
        "KARYO_RUST_CONTEXT_FIXTURE=${KARYO_CONTEXT_FIXTURE}")
endif()
