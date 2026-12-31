if(NOT KARYO_BUILD_SESSION)
    return()
endif()
include(${CMAKE_CURRENT_LIST_DIR}/DesktopAccounts.cmake)
include(${CMAKE_CURRENT_LIST_DIR}/Toplevels.cmake)
include(${CMAKE_CURRENT_LIST_DIR}/DesktopSpaces.cmake)
include(${CMAKE_CURRENT_LIST_DIR}/TemporaryDesktopMenu.cmake)
include(${CMAKE_CURRENT_LIST_DIR}/Wifi.cmake)
if(NOT TARGET Qt6::WaylandClientPrivate)
    find_package(Qt6 REQUIRED COMPONENTS WaylandClientPrivate)
endif()
find_package(LayerShellQt REQUIRED)
find_package(PolkitQt6-1 REQUIRED)
include(${CMAKE_CURRENT_LIST_DIR}/ProfileControl.cmake)
set(shell_dir "${PROJECT_SOURCE_DIR}/shell/src")
add_library(karyo-shell-core STATIC
    ${shell_dir}/buttons.cpp ${shell_dir}/buttons.h
    ${shell_dir}/workspaceopening.cpp ${shell_dir}/workspaceopening.h
    ${shell_dir}/workspacemenu.cpp ${shell_dir}/workspacemenu.h
    ${shell_dir}/taskbarfiledrop.cpp ${shell_dir}/taskbarfiledrop.h
    ${shell_dir}/flyout.cpp ${shell_dir}/flyout.h
    ${shell_dir}/layersurface.cpp ${shell_dir}/layersurface.h
    ${shell_dir}/networkstatus.cpp ${shell_dir}/networkstatus.h
    ${shell_dir}/sessionlocker.cpp ${shell_dir}/sessionlocker.h
    ${shell_dir}/keyboardlayout.cpp ${shell_dir}/keyboardlayout.h
    ${shell_dir}/launcherbadges.cpp ${shell_dir}/launcherbadges.h
)
target_include_directories(karyo-shell-core PUBLIC ${shell_dir} ${CMAKE_CURRENT_BINARY_DIR})
target_link_libraries(karyo-shell-core PUBLIC karyo-desktop-accounts Karyo::Style karyo-file-presentation karyo-file-operations karyo-toplevels karyo-wifi Qt6::DBus Qt6::WaylandClient LayerShellQt::Interface)
target_link_libraries(karyo-shell-core PRIVATE Qt6::WaylandClientPrivate)
# Qt 6.8 data-device headers include their private global header by basename.
get_target_property(wayland_includes Qt6::WaylandClient INTERFACE_INCLUDE_DIRECTORIES)
get_target_property(wayland_version Qt6::WaylandClientPrivate _qt_package_version)
find_path(wayland_private_leaf qtwaylandclientglobal_p.h
    HINTS ${wayland_includes}
    PATH_SUFFIXES "${wayland_version}/QtWaylandClient/private" REQUIRED)
target_include_directories(karyo-shell-core PRIVATE "${wayland_private_leaf}")

target_link_libraries(karyo-shell-core PUBLIC karyo-desktop-spaces karyo-temporary-desktop-menu)
qt6_generate_wayland_protocol_client_sources(karyo-shell-core FILES
    ${PROJECT_SOURCE_DIR}/shell/protocols/openkaryon-keyboard-layout-v1.xml)

add_library(karyo-shell-tray STATIC
    ${shell_dir}/tray/dbusmenu.cpp ${shell_dir}/tray/dbusmenu.h
    ${shell_dir}/tray/statusnotifierwatcher.cpp ${shell_dir}/tray/statusnotifierwatcher.h
    ${shell_dir}/tray/trayhost.cpp ${shell_dir}/tray/trayhost.h
    ${shell_dir}/tray/trayitem.cpp ${shell_dir}/tray/trayitem.h
    ${shell_dir}/trayflyout.cpp ${shell_dir}/trayflyout.h)
target_link_libraries(karyo-shell-tray PUBLIC karyo-shell-core)
if(BUILD_TESTING)
    add_executable(karyo-tray-test tests/traymenutest.cpp)
    target_link_libraries(karyo-tray-test PRIVATE karyo-shell-tray)
    add_test(NAME tray-context-menu COMMAND dbus-run-session -- $<TARGET_FILE:karyo-tray-test>)
    set_tests_properties(tray-context-menu PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
endif()

add_library(karyo-shell-services STATIC
    ${shell_dir}/notify/notificationbanner.cpp ${shell_dir}/notify/notificationbanner.h
    ${shell_dir}/notify/notificationcard.cpp ${shell_dir}/notify/notificationcard.h
    ${shell_dir}/notify/notificationcenter.cpp ${shell_dir}/notify/notificationcenter.h
    ${shell_dir}/notify/notificationserver.cpp ${shell_dir}/notify/notificationserver.h
    ${shell_dir}/polkit/authdialog.cpp ${shell_dir}/polkit/authdialog.h
    ${shell_dir}/polkit/polkitagent.cpp ${shell_dir}/polkit/polkitagent.h)
target_link_libraries(karyo-shell-services PUBLIC karyo-shell-core PolkitQt6-1::Agent)

add_library(karyo-shell-start STATIC
    ${shell_dir}/start/appindex.cpp ${shell_dir}/start/appindex.h
    ${shell_dir}/start/symbols.cpp ${shell_dir}/start/symbols.h)
target_link_libraries(karyo-shell-start PUBLIC karyo-shell-core)

target_sources(karyo-shell-start PRIVATE
    ${shell_dir}/start/startwidgets.cpp ${shell_dir}/start/startwidgets.h)

target_sources(karyo-shell-start PRIVATE
    ${shell_dir}/start/startmenu.cpp ${shell_dir}/start/startmenu.h)
if(BUILD_TESTING)
    add_executable(karyo-start-test tests/startfiltertest.cpp)
    target_link_libraries(karyo-start-test PRIVATE karyo-shell-start Qt6::Test)
    target_compile_definitions(karyo-start-test PRIVATE
        KARYO_APPLICATION_SOURCE_DIR="${PROJECT_SOURCE_DIR}/apps")
    add_test(NAME start-search-filters COMMAND karyo-start-test)
    set_tests_properties(start-search-filters PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
endif()

add_library(karyo-shell-quick STATIC
    ${shell_dir}/quick/quicksettings.cpp ${shell_dir}/quick/quicksettings.h
    ${shell_dir}/quick/systemcontrols.cpp ${shell_dir}/quick/systemcontrols.h)
target_link_libraries(karyo-shell-quick PUBLIC karyo-shell-core karyo-shell-start karyo-shell-services)

add_library(karyo-shell-desktop STATIC
    ${shell_dir}/desktopicons.cpp ${shell_dir}/desktopicons.h
    ${shell_dir}/wallpaper.cpp ${shell_dir}/wallpaper.h)
target_link_libraries(karyo-shell-desktop PUBLIC karyo-shell-core)
if(BUILD_TESTING)
    add_executable(karyo-workspace-menu-test tests/workspacemenutest.cpp)
    target_link_libraries(karyo-workspace-menu-test PRIVATE karyo-shell-core Qt6::Test)
    add_test(NAME workspace-menu-actions COMMAND karyo-workspace-menu-test)
    set_tests_properties(workspace-menu-actions PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

    add_executable(karyo-workspace-popup-native tests/workspacepopupnative.cpp)
    target_link_libraries(karyo-workspace-popup-native PRIVATE karyo-shell-core Qt6::Test)
    option(KARYO_TEST_WORKSPACE_POPUP_NATIVE "Test workspace popup pixels under private labwc (requires grim/wlrctl)" OFF)
    if(KARYO_TEST_WORKSPACE_POPUP_NATIVE)
        add_test(NAME workspace-popup-wayland COMMAND ${Python3_EXECUTABLE}
            ${PROJECT_SOURCE_DIR}/tests/native_workspace_popup.py $<TARGET_FILE:karyo-workspace-popup-native>
            ${CMAKE_CURRENT_BINARY_DIR}/workspace-popup-proof)
        set_tests_properties(workspace-popup-wayland PROPERTIES TIMEOUT 60)
    endif()
endif()

add_library(karyo-appearance-publisher STATIC
    ${shell_dir}/appearancepublisher.cpp ${shell_dir}/appearancepublisher.h)
target_include_directories(karyo-appearance-publisher PUBLIC ${shell_dir})
target_link_libraries(karyo-appearance-publisher PUBLIC Qt6::Core)
if(BUILD_TESTING)
    add_executable(karyo-appearance-publisher-test tests/appearancepublishertest.cpp)
    target_link_libraries(karyo-appearance-publisher-test PRIVATE karyo-appearance-publisher Qt6::Test)
    if(KARYO_BUILD_GREETER)
        target_link_libraries(karyo-appearance-publisher-test PRIVATE karyo-greeter-appearance)
        target_compile_definitions(karyo-appearance-publisher-test PRIVATE KARYO_GREETER_INTEROP)
    endif()
    add_test(NAME appearance-publication COMMAND karyo-appearance-publisher-test)
    set_tests_properties(appearance-publication PROPERTIES TIMEOUT 30)
endif()

qt_add_executable(karyo-shell
    ${shell_dir}/main.cpp ${shell_dir}/taskbar.cpp ${shell_dir}/taskbar.h
    ${shell_dir}/shellservice.cpp ${shell_dir}/shellservice.h)
target_link_libraries(karyo-shell PRIVATE karyo-profile-control karyo-appearance-publisher karyo-shell-core karyo-shell-start
    karyo-shell-tray karyo-shell-services karyo-shell-quick karyo-shell-desktop)
install(TARGETS karyo-shell RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR} COMPONENT shell-runtime)
install(FILES LICENSE docs/PROVENANCE.md
    DESTINATION ${CMAKE_INSTALL_DATADIR}/doc/karyo-shell COMPONENT shell-runtime)

install(FILES shell/protocols/openkaryon-keyboard-layout-v1.xml
    shell/protocols/wlr-foreign-toplevel-management-unstable-v1.xml
    DESTINATION ${CMAKE_INSTALL_DATADIR}/doc/karyo-shell/protocols COMPONENT shell-runtime)

karyo_add_translation(karyo-shell "${PROJECT_SOURCE_DIR}/shell/translations/karyo-shell_ru.ts")

if(BUILD_TESTING)
    add_executable(karyo-shell-services-test tests/shellservicetest.cpp)
    target_link_libraries(karyo-shell-services-test PRIVATE karyo-shell-services Qt6::Test)
    add_test(NAME shell-services-policy COMMAND karyo-shell-services-test)
    set_tests_properties(shell-services-policy PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
endif()

# Qt 6.10's portal registry resolves service identities through desktop files.
install(FILES shell/data/karyo-shell.desktop
    DESTINATION ${CMAKE_INSTALL_DATADIR}/applications COMPONENT shell-runtime)

if(BUILD_TESTING)
    add_executable(karyo-desktop-spaces-probe ${PROJECT_SOURCE_DIR}/tests/desktopspacesprobe.cpp)
    target_link_libraries(karyo-desktop-spaces-probe PRIVATE karyo-desktop-spaces)
    add_test(NAME desktops-native-window-groups COMMAND ${Python3_EXECUTABLE}
        ${PROJECT_SOURCE_DIR}/tests/native_desktop_spaces.py $<TARGET_FILE:karyo-desktop-spaces-probe>
        ${CMAKE_CURRENT_BINARY_DIR}/desktop-spaces-native-proof)
    set_tests_properties(desktops-native-window-groups PROPERTIES TIMEOUT 60)
endif()

if(BUILD_TESTING)
    add_executable(karyo-temporary-desktop-test ${PROJECT_SOURCE_DIR}/tests/temporarydesktoptest.cpp)
    target_link_libraries(karyo-temporary-desktop-test PRIVATE
        karyo-desktop-spaces Qt6::Test)
    option(KARYO_TEST_TEMPORARY_DESKTOPS "Test the compositor temporary-desktop protocol" OFF)
    if(KARYO_TEST_TEMPORARY_DESKTOPS)
        add_test(NAME desktops-native-temporary COMMAND ${Python3_EXECUTABLE}
            ${PROJECT_SOURCE_DIR}/tests/native_temporary_desktop.py $<TARGET_FILE:karyo-temporary-desktop-test>
            ${CMAKE_CURRENT_BINARY_DIR}/temporary-desktop-proof)
        set_tests_properties(desktops-native-temporary PROPERTIES TIMEOUT 90)
    endif()
endif()

if(BUILD_TESTING)
    add_executable(karyo-desktop-icons-test tests/desktopiconstest.cpp)
    target_link_libraries(karyo-desktop-icons-test PRIVATE karyo-shell-desktop Qt6::Test)
    add_test(NAME desktop-live-shortcuts COMMAND karyo-desktop-icons-test)
    set_tests_properties(desktop-live-shortcuts PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

    add_executable(karyo-launcher-badges-test tests/launcherbadgestest.cpp)
    add_executable(karyo-window-origin-probe EXCLUDE_FROM_ALL tests/windoworiginprobe.cpp)
    target_link_libraries(karyo-window-origin-probe PRIVATE karyo-toplevels Qt6::Gui)
    target_link_libraries(karyo-launcher-badges-test PRIVATE karyo-shell-core Qt6::Test)
    add_test(NAME launcher-unread-indicator COMMAND dbus-run-session -- $<TARGET_FILE:karyo-launcher-badges-test>)
    set_tests_properties(launcher-unread-indicator PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

    add_executable(karyo-session-locker-test tests/sessionlockertest.cpp)
    target_link_libraries(karyo-session-locker-test PRIVATE karyo-shell-core Qt6::Test)
    add_test(NAME session-lock-lifecycle COMMAND karyo-session-locker-test)
    set_tests_properties(session-lock-lifecycle PROPERTIES TIMEOUT 60)
endif()

if(BUILD_TESTING)
    add_executable(karyo-tray-icons-test tests/trayicontest.cpp)
    target_link_libraries(karyo-tray-icons-test PRIVATE karyo-shell-tray Qt6::Test)
    add_test(NAME tray-native-icon-updates COMMAND dbus-run-session -- $<TARGET_FILE:karyo-tray-icons-test>)
    set_tests_properties(tray-native-icon-updates PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
endif()

if(BUILD_TESTING)
    add_executable(karyo-dock-file-drag-test tests/dockfiledragtest.cpp)
    target_link_libraries(karyo-dock-file-drag-test PRIVATE karyo-shell-core Qt6::Test)
    add_test(NAME taskbar-file-drag-dwell COMMAND karyo-dock-file-drag-test)
    set_tests_properties(taskbar-file-drag-dwell PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
endif()

if(BUILD_TESTING)
    add_executable(karyo-taskbar-file-drag-test tests/taskbarfiledragtest.cpp
        ${shell_dir}/taskbar.cpp ${shell_dir}/taskbar.h)
    target_link_libraries(karyo-taskbar-file-drag-test PRIVATE karyo-profile-control
        karyo-shell-core karyo-shell-start karyo-shell-tray karyo-shell-services
        karyo-shell-quick karyo-shell-desktop Qt6::Test)
    find_package(PkgConfig REQUIRED)
    pkg_check_modules(TaskbarDragWayland REQUIRED IMPORTED_TARGET wayland-client)
    find_program(TaskbarDragScanner wayland-scanner REQUIRED)
    set(drag_protocol_dir "${CMAKE_CURRENT_BINARY_DIR}/taskbar-drag-protocol")
    file(MAKE_DIRECTORY "${drag_protocol_dir}")
    set(drag_protocol "${PROJECT_SOURCE_DIR}/integrations/win32/tests/protocols/wlr-virtual-pointer-unstable-v1.xml")
    add_custom_command(OUTPUT "${drag_protocol_dir}/pointer.h" "${drag_protocol_dir}/pointer.c"
        COMMAND ${TaskbarDragScanner} client-header "${drag_protocol}" "${drag_protocol_dir}/pointer.h"
        COMMAND ${TaskbarDragScanner} private-code "${drag_protocol}" "${drag_protocol_dir}/pointer.c"
        DEPENDS "${drag_protocol}")
    add_executable(karyo-taskbar-drag-pointer integrations/win32/tests/pointer-probe.c
        "${drag_protocol_dir}/pointer.c" "${drag_protocol_dir}/pointer.h")
    target_include_directories(karyo-taskbar-drag-pointer PRIVATE "${drag_protocol_dir}")
    target_link_libraries(karyo-taskbar-drag-pointer PRIVATE PkgConfig::TaskbarDragWayland)
    add_dependencies(karyo-taskbar-file-drag-test karyo-taskbar-drag-pointer)
    add_test(NAME taskbar-native-file-drag COMMAND ${Python3_EXECUTABLE}
        ${PROJECT_SOURCE_DIR}/tests/native_taskbar_file_drag.py
        $<TARGET_FILE:karyo-taskbar-file-drag-test> ${CMAKE_CURRENT_BINARY_DIR}/taskbar-drag-proof)
    set_tests_properties(taskbar-native-file-drag PROPERTIES TIMEOUT 90)
endif()
