if(TARGET karyo-desktop-spaces)
    return()
endif()
include(${CMAKE_CURRENT_LIST_DIR}/TemporaryDesktops.cmake)
add_library(karyo-desktop-spaces STATIC
    ${PROJECT_SOURCE_DIR}/shell/src/desktopspaces.cpp
    ${PROJECT_SOURCE_DIR}/shell/src/desktopspaces.h)
target_include_directories(karyo-desktop-spaces PUBLIC
    ${PROJECT_SOURCE_DIR}/shell/src ${CMAKE_CURRENT_BINARY_DIR})
target_compile_definitions(karyo-desktop-spaces PRIVATE
    KARYO_SESSION_DESKTOPS="${CMAKE_INSTALL_FULL_LIBEXECDIR}/karyo/session-desktops")
target_link_libraries(karyo-desktop-spaces PUBLIC
    Qt6::Widgets Qt6::WaylandClient karyo-temporary-desktop)
target_link_libraries(karyo-desktop-spaces PRIVATE Qt6::WaylandClientPrivate)
qt6_generate_wayland_protocol_client_sources(karyo-desktop-spaces FILES
    ${PROJECT_SOURCE_DIR}/shell/protocols/ext-workspace-v1.xml)
