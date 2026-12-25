# SPDX-License-Identifier: GPL-3.0-or-later
# Builds and installs the Rust broker behind `karyo-profile-clipboard --serve`.
#
# cmake/Profiles.cmake includes this file after the rest of the clipboard component
# and selects KARYO_CARGO and KARYO_CARGO_HOME. The broker is built and installed or
# the step fails. See profiles/rust/clipboard/README.md.
set(clipboard_crate "${CMAKE_CURRENT_LIST_DIR}/rust/clipboard")
set(clipboard_build "${CMAKE_CURRENT_BINARY_DIR}/clipboard-rust")
set(clipboard_stage "${clipboard_build}/source")
set(clipboard_target "${clipboard_build}/target")

# Cargo writes its lockfile next to the manifest, but the source may be read-only
# and a lockfile for distribution crates is not portable. Cargo therefore only
# sees a copy of exactly these inputs, which is resolved once.
file(GLOB_RECURSE clipboard_inputs RELATIVE "${clipboard_crate}" CONFIGURE_DEPENDS
    "${clipboard_crate}/src/*.rs" "${clipboard_crate}/tests/*.rs" "${clipboard_crate}/examples/*.rs")
list(PREPEND clipboard_inputs Cargo.toml)
list(TRANSFORM clipboard_inputs PREPEND "${clipboard_crate}/" OUTPUT_VARIABLE clipboard_dependencies)

# An added or removed input or another toolchain changes the text of this script.
# The copy depends on it, because Make does not notice a changed command.
file(CONFIGURE OUTPUT "${clipboard_build}/stage.cmake" CONTENT [[
file(REMOVE_RECURSE "@clipboard_stage@")
if(EXISTS "@clipboard_stage@")
    message(FATAL_ERROR "Cannot replace @clipboard_stage@")
endif()
foreach(input IN ITEMS @clipboard_inputs@)
    configure_file("@clipboard_crate@/${input}" "@clipboard_stage@/${input}" COPYONLY)
endforeach()
set(ENV{CARGO_HOME} "@KARYO_CARGO_HOME@")
execute_process(COMMAND "@KARYO_CARGO@" generate-lockfile --offline
    --manifest-path "@clipboard_stage@/Cargo.toml" COMMAND_ERROR_IS_FATAL ANY)
]] @ONLY)
add_custom_command(OUTPUT "${clipboard_stage}/Cargo.lock"
    COMMAND "${CMAKE_COMMAND}" -P "${clipboard_build}/stage.cmake"
    DEPENDS ${clipboard_dependencies} "${clipboard_build}/stage.cmake"
    COMMENT "Staging the Rust family clipboard broker"
    VERBATIM)

set(clipboard_environment "${CMAKE_COMMAND}" -E env "CARGO_HOME=${KARYO_CARGO_HOME}")
set(clipboard_options --offline --locked --manifest-path "${clipboard_stage}/Cargo.toml"
    --target-dir "${clipboard_target}")

# Cargo decides what is out of date, so the target always asks it.
add_custom_target(karyo-profile-clipboard-broker ALL
    COMMAND ${clipboard_environment} "${KARYO_CARGO}" build --release ${clipboard_options}
        --bin profile-clipboard-broker
    DEPENDS "${clipboard_stage}/Cargo.lock"
    BYPRODUCTS "${clipboard_target}/release/profile-clipboard-broker"
    COMMENT "Building the Rust family clipboard broker"
    VERBATIM)
install(PROGRAMS "${clipboard_target}/release/profile-clipboard-broker"
    DESTINATION ${CMAKE_INSTALL_LIBEXECDIR}/karyo COMPONENT profile-clipboard-runtime)
install(FILES "${clipboard_crate}/README.md"
    DESTINATION ${CMAKE_INSTALL_DATADIR}/doc/karyo-profile-clipboard
    RENAME RUST_BROKER.md COMPONENT profile-clipboard-runtime)

if(BUILD_TESTING)
    find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
    add_custom_target(karyo-profile-clipboard-fixture ALL
        COMMAND ${clipboard_environment} "${KARYO_CARGO}" build --release ${clipboard_options}
            --example parity_fixture
        BYPRODUCTS "${clipboard_target}/release/examples/parity_fixture"
        COMMENT "Building the clipboard parity fixture"
        VERBATIM)
    # The broker target stages the sources for both.
    add_dependencies(karyo-profile-clipboard-fixture karyo-profile-clipboard-broker)
    add_test(NAME profile-clipboard-rust
        COMMAND ${clipboard_environment} "${KARYO_CARGO}" test ${clipboard_options})
    set_tests_properties(profile-clipboard-rust PROPERTIES TIMEOUT 600)
    # Compares the built programs with the Python client and a model in the tests.
    add_test(NAME profile-clipboard-parity COMMAND ${Python3_EXECUTABLE} -B -m unittest discover
        -s "${CMAKE_CURRENT_LIST_DIR}/tests" -p "test_rust_clipboard*.py" -v)
    set_tests_properties(profile-clipboard-parity PROPERTIES TIMEOUT 120 ENVIRONMENT
        "KARYO_CLIPBOARD_BROKER=${clipboard_target}/release/profile-clipboard-broker;KARYO_CLIPBOARD_FIXTURE=${clipboard_target}/release/examples/parity_fixture")
endif()
