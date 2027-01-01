find_package(Qt6 6.4 REQUIRED COMPONENTS Network)
find_package(PkgConfig REQUIRED)
pkg_check_modules(VNC_CLIENT REQUIRED IMPORTED_TARGET libvncclient>=0.9.15)
add_library(karyo-remote-session STATIC src/remotesession.cpp src/remotesession.h)
target_include_directories(karyo-remote-session PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/src)
target_link_libraries(karyo-remote-session PUBLIC Qt6::Gui Qt6::Network PRIVATE PkgConfig::VNC_CLIENT)
option(KARYO_REMOTE_UI "Build the remote desktop application" ON)
if(KARYO_REMOTE_UI)
    include(${PROJECT_SOURCE_DIR}/cmake/TemporaryDesktops.cmake)
    include(${PROJECT_SOURCE_DIR}/cmake/TemporaryDesktopMenu.cmake)
    add_library(karyo-remote-ui STATIC src/remotecanvas.cpp src/remotecanvas.h
        src/remotewindow.cpp src/remotewindow.h)
    target_include_directories(karyo-remote-ui PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/src)
    target_link_libraries(karyo-remote-ui PUBLIC karyo-remote-session karyo-temporary-desktop-menu Karyo::Style)
    qt_add_executable(karyo-remote src/main.cpp)
    target_link_libraries(karyo-remote PRIVATE karyo-remote-ui)
    karyo_add_translation(karyo-remote "${CMAKE_CURRENT_SOURCE_DIR}/translations/karyo-remote_ru.ts")
    install(TARGETS karyo-remote RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR} COMPONENT remote-runtime)
    karyo_install_desktop_entry(data/karyo-remote.desktop remote-runtime)
    install(FILES ${PROJECT_SOURCE_DIR}/LICENSE ${PROJECT_SOURCE_DIR}/docs/PROVENANCE.md
        DESTINATION ${CMAKE_INSTALL_DATADIR}/doc/karyo-remote COMPONENT remote-runtime)
endif()
if(BUILD_TESTING)
    find_package(Qt6 REQUIRED COMPONENTS Test)
    pkg_check_modules(VNC_SERVER REQUIRED IMPORTED_TARGET libvncserver>=0.9.15)
    add_library(karyo-vnc-fixture STATIC tests/vncfixture.cpp tests/vncfixture.h)
    target_include_directories(karyo-vnc-fixture PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/tests)
    target_link_libraries(karyo-vnc-fixture PUBLIC Qt6::Gui Qt6::Network PRIVATE PkgConfig::VNC_SERVER)
    add_executable(karyo-remote-session-test tests/remotesessiontest.cpp)
    target_link_libraries(karyo-remote-session-test PRIVATE karyo-remote-session karyo-vnc-fixture Qt6::Test)
    add_test(NAME remote-vnc-session COMMAND karyo-remote-session-test)
    set_tests_properties(remote-vnc-session PROPERTIES TIMEOUT 60)
    if(KARYO_REMOTE_UI)
        include(${PROJECT_SOURCE_DIR}/cmake/DesktopSpaces.cmake)
        find_package(Python3 REQUIRED COMPONENTS Interpreter)
        # Reuse the existing neutral compositor-input fixture; no runtime
        # integration or external application is part of this test helper.
        pkg_check_modules(REMOTE_POINTER REQUIRED IMPORTED_TARGET wayland-client)
        find_program(REMOTE_POINTER_SCANNER wayland-scanner REQUIRED)
        set(pointer_xml "${PROJECT_SOURCE_DIR}/integrations/win32/tests/protocols/wlr-virtual-pointer-unstable-v1.xml")
        add_custom_command(OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/pointer.h"
            COMMAND ${REMOTE_POINTER_SCANNER} client-header ${pointer_xml} "${CMAKE_CURRENT_BINARY_DIR}/pointer.h"
            DEPENDS ${pointer_xml} VERBATIM)
        add_custom_command(OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/pointer.c"
            COMMAND ${REMOTE_POINTER_SCANNER} private-code ${pointer_xml} "${CMAKE_CURRENT_BINARY_DIR}/pointer.c"
            DEPENDS ${pointer_xml} VERBATIM)
        add_executable(karyo-remote-pointer-probe
            ${PROJECT_SOURCE_DIR}/integrations/win32/tests/pointer-probe.c
            "${CMAKE_CURRENT_BINARY_DIR}/pointer.h" "${CMAKE_CURRENT_BINARY_DIR}/pointer.c")
        target_include_directories(karyo-remote-pointer-probe PRIVATE ${CMAKE_CURRENT_BINARY_DIR})
        target_link_libraries(karyo-remote-pointer-probe PRIVATE PkgConfig::REMOTE_POINTER)
        add_executable(karyo-remote-window-test tests/remotewindowtest.cpp)
        add_dependencies(karyo-remote-window-test karyo-remote-pointer-probe karyo-remote)
        target_compile_definitions(karyo-remote-window-test PRIVATE
            REMOTE_VIEWER="$<TARGET_FILE:karyo-remote>"
            REMOTE_POINTER_PROBE="$<TARGET_FILE:karyo-remote-pointer-probe>")
        target_link_libraries(karyo-remote-window-test PRIVATE
            karyo-remote-ui karyo-desktop-spaces karyo-vnc-fixture Qt6::Test)
        if(KARYO_TEST_TEMPORARY_DESKTOPS)
            add_test(NAME remote-vnc-native-window COMMAND ${Python3_EXECUTABLE}
                ${PROJECT_SOURCE_DIR}/tests/native_remote_viewer.py $<TARGET_FILE:karyo-remote-window-test>
                ${CMAKE_CURRENT_BINARY_DIR}/native-viewer-proof)
            set_tests_properties(remote-vnc-native-window PROPERTIES TIMEOUT 90)
        endif()
    endif()
endif()
