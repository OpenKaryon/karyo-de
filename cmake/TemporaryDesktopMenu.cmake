if(TARGET karyo-temporary-desktop-menu)
    return()
endif()
include(${CMAKE_CURRENT_LIST_DIR}/TemporaryDesktops.cmake)
find_package(Qt6 REQUIRED COMPONENTS DBus)
add_library(karyo-temporary-desktop-menu STATIC
    ${PROJECT_SOURCE_DIR}/src/wayland/temporarydesktopmenu.cpp
    ${PROJECT_SOURCE_DIR}/src/wayland/temporarydesktopmenu.h)
target_include_directories(karyo-temporary-desktop-menu PUBLIC ${PROJECT_SOURCE_DIR}/src/wayland)
target_link_libraries(karyo-temporary-desktop-menu PUBLIC karyo-temporary-desktop Qt6::DBus Qt6::Widgets)
