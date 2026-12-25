# Optional ordinary-user X11/Wayland transport, independently of profiles/VMware.
get_filename_component(xclipboard_source "${CMAKE_CURRENT_LIST_DIR}/../integrations/clipboard" ABSOLUTE)

# The X11 owner is a Rust program, and nothing replaces it. Without Cargo, its home
# or a crate, the configuration or the build stops with an error.
find_program(KARYO_CARGO cargo REQUIRED DOC "Cargo 1.85 or later")
if(NOT KARYO_CARGO_HOME)
    # Look at the environment again after a configuration that stopped below.
    unset(KARYO_CARGO_HOME CACHE)
endif()
set(KARYO_CARGO_HOME "$ENV{CARGO_HOME}" CACHE PATH
    "Cargo home with a configuration for the distribution's crates")
if(NOT IS_DIRECTORY "${KARYO_CARGO_HOME}")
    message(FATAL_ERROR "The X11 clipboard owner needs an existing KARYO_CARGO_HOME. "
        "${xclipboard_source}/rust/owner/README.md describes its configuration.")
endif()

# Cargo works on a copy of the crate. Its lock file and all of its output stay in
# the build tree, and the source tree can be read-only.
set(xclipboard_crate "${xclipboard_source}/rust/owner")
set(xclipboard_build "${CMAKE_CURRENT_BINARY_DIR}/xclipboard-rust")
set(xclipboard_owner "${xclipboard_build}/target/release/karyo-xclipboard-owner")
set(xclipboard_installed "${xclipboard_build}/installed")
set(xclipboard_cargo "${CMAKE_COMMAND}" -E env "CARGO_HOME=${KARYO_CARGO_HOME}"
    "CARGO_TARGET_DIR=${xclipboard_build}/target" "${KARYO_CARGO}")
set(xclipboard_manifest --manifest-path "${xclipboard_build}/source/Cargo.toml")

# Every build takes all steps, because only Cargo knows whether something changed.
# The old program and its test installation go first, so that a failure leaves
# nothing to install or test. Cargo puts an unchanged program back without compiling.
add_custom_target(karyo-xclipboard-owner ALL
    COMMAND "${CMAKE_COMMAND}" -E rm -rf "${xclipboard_owner}" "${xclipboard_installed}"
    COMMAND "${CMAKE_COMMAND}" "-DSOURCE=${xclipboard_crate}" "-DSTAGE=${xclipboard_build}/source"
        -P "${xclipboard_crate}/stage.cmake"
    COMMAND ${xclipboard_cargo} generate-lockfile --offline ${xclipboard_manifest}
    COMMAND ${xclipboard_cargo} build --release --offline --locked ${xclipboard_manifest}
    COMMENT "Building the X11 clipboard owner with Cargo" VERBATIM)
set_property(DIRECTORY APPEND PROPERTY ADDITIONAL_CLEAN_FILES "${xclipboard_build}")

configure_file("${xclipboard_source}/entrypoint.in" "${CMAKE_CURRENT_BINARY_DIR}/karyo-xclipboard" @ONLY)
install(PROGRAMS "${CMAKE_CURRENT_BINARY_DIR}/karyo-xclipboard"
    DESTINATION ${CMAKE_INSTALL_BINDIR} COMPONENT xclipboard-runtime)
# bridge.py starts the owner from the directory that contains its package.
install(PROGRAMS "${xclipboard_owner}"
    DESTINATION ${CMAKE_INSTALL_LIBEXECDIR}/karyo/clipboard COMPONENT xclipboard-runtime)
install(FILES "${xclipboard_source}/karyo_xclipboard/__init__.py"
    "${xclipboard_source}/karyo_xclipboard/bridge.py"
    DESTINATION ${CMAKE_INSTALL_LIBEXECDIR}/karyo/clipboard/karyo_xclipboard COMPONENT xclipboard-runtime)
install(FILES "${xclipboard_source}/../../LICENSE" "${xclipboard_source}/README.md"
    DESTINATION ${CMAKE_INSTALL_DATADIR}/doc/karyo-xclipboard COMPONENT xclipboard-runtime)

if(BUILD_TESTING)
    find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
    add_test(NAME xclipboard-rust
        COMMAND ${xclipboard_cargo} test --offline --locked ${xclipboard_manifest})
    set_tests_properties(xclipboard-rust PROPERTIES TIMEOUT 600)

    # The protocol tests run a private installation, so that the bridge finds the
    # built owner in the same way as on a real system.
    add_custom_target(karyo-xclipboard-installed ALL
        COMMAND "${CMAKE_COMMAND}" -E env "DESTDIR=${xclipboard_installed}"
            "${CMAKE_COMMAND}" --install "${CMAKE_BINARY_DIR}" --component xclipboard-runtime
        COMMENT "Installing the clipboard transport for its tests" VERBATIM)
    add_dependencies(karyo-xclipboard-installed karyo-xclipboard-owner)
    add_test(NAME xclipboard-protocol COMMAND ${Python3_EXECUTABLE} -m unittest discover
        -s ${xclipboard_source}/tests -v)
    set_tests_properties(xclipboard-protocol PROPERTIES ENVIRONMENT
        "PYTHONDONTWRITEBYTECODE=1;KARYO_XCLIPBOARD_TEST_MODULES=${xclipboard_installed}${CMAKE_INSTALL_FULL_LIBEXECDIR}/karyo/clipboard")
endif()
