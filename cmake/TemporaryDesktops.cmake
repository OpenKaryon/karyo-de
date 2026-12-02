if(TARGET karyo-temporary-desktop)
    return()
endif()
find_package(Qt6 6.4 REQUIRED COMPONENTS WaylandClient)
if(NOT TARGET Qt6::WaylandClientPrivate)
    find_package(Qt6 REQUIRED COMPONENTS WaylandClientPrivate)
endif()
add_library(karyo-temporary-desktop STATIC
    ${PROJECT_SOURCE_DIR}/src/wayland/temporarydesktop.cpp
    ${PROJECT_SOURCE_DIR}/src/wayland/temporarydesktop.h)
target_include_directories(karyo-temporary-desktop PUBLIC
    ${PROJECT_SOURCE_DIR}/src/wayland ${CMAKE_CURRENT_BINARY_DIR})
target_link_libraries(karyo-temporary-desktop PUBLIC Qt6::Gui Qt6::WaylandClient)
target_link_libraries(karyo-temporary-desktop PRIVATE Qt6::WaylandClientPrivate)
qt6_generate_wayland_protocol_client_sources(karyo-temporary-desktop FILES
    ${PROJECT_SOURCE_DIR}/shell/protocols/karyo-temporary-desktop-v1.xml)
