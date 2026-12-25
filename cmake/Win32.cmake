get_filename_component(win32_source "${CMAKE_CURRENT_LIST_DIR}/../integrations/win32" ABSOLUTE)
include("${CMAKE_CURRENT_LIST_DIR}/DesktopAssociations.cmake")
configure_file("${win32_source}/entrypoint.in" "${CMAKE_CURRENT_BINARY_DIR}/karyo-win32" @ONLY)
install(PROGRAMS "${CMAKE_CURRENT_BINARY_DIR}/karyo-win32" DESTINATION ${CMAKE_INSTALL_BINDIR} COMPONENT win32-runtime)
install(DIRECTORY "${win32_source}/karyo_win32" DESTINATION ${CMAKE_INSTALL_LIBEXECDIR}/karyo/win32
    COMPONENT win32-runtime FILES_MATCHING PATTERN "*.py" PATTERN "__pycache__" EXCLUDE)
# The launcher's file picker and error window. The entrypoint names this path.
find_package(Qt6 6.4 REQUIRED COMPONENTS Widgets)
add_executable(karyo-win32-dialog "${win32_source}/dialog/main.cpp")
target_compile_features(karyo-win32-dialog PRIVATE cxx_std_17)
target_compile_options(karyo-win32-dialog PRIVATE
    $<$<CXX_COMPILER_ID:GNU,Clang>:-Wall;-Wextra;-Wpedantic>)
target_link_libraries(karyo-win32-dialog PRIVATE Qt6::Widgets)
install(TARGETS karyo-win32-dialog
    RUNTIME DESTINATION ${CMAKE_INSTALL_LIBEXECDIR}/karyo COMPONENT win32-runtime)
karyo_install_desktop_entry("${win32_source}/karyo-win32.desktop" win32-runtime)
install(FILES "${win32_source}/karyo-mimeapps.list"
    DESTINATION ${CMAKE_INSTALL_DATADIR}/applications COMPONENT win32-runtime)
install(FILES "${win32_source}/karyo-win32.xml" DESTINATION ${CMAKE_INSTALL_DATADIR}/mime/packages COMPONENT win32-runtime)
install(FILES "${win32_source}/../../LICENSE" "${win32_source}/README.md"
    DESTINATION ${CMAKE_INSTALL_DATADIR}/doc/karyo-win32 COMPONENT win32-runtime)
# Independent caption resources used by the optional native compositor patches.
install(DIRECTORY "${win32_source}/theme/"
    DESTINATION ${CMAKE_INSTALL_DATADIR}/themes/Karyo-Windows/labwc
    COMPONENT win32-runtime FILES_MATCHING PATTERN "*.svg")
if(BUILD_TESTING)
    find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
    add_test(NAME win32-launch-policy COMMAND ${Python3_EXECUTABLE} -m unittest discover -s ${win32_source}/tests -v)
    set_tests_properties(win32-launch-policy PROPERTIES ENVIRONMENT "PYTHONDONTWRITEBYTECODE=1")

    # Test-only: operates the widgets inside the unmodified helper, never installed.
    add_library(karyo-win32-dialog-probe MODULE "${win32_source}/tests/dialog-probe.cpp")
    target_compile_features(karyo-win32-dialog-probe PRIVATE cxx_std_17)
    target_compile_options(karyo-win32-dialog-probe PRIVATE
        $<$<CXX_COMPILER_ID:GNU,Clang>:-Wall;-Wextra;-Wpedantic>)
    target_link_libraries(karyo-win32-dialog-probe PRIVATE Qt6::Widgets)
    set_target_properties(karyo-win32-dialog-probe PROPERTIES PREFIX "")
    # Skipped for root, because the launcher and the helper refuse to run then.
    add_test(NAME win32-native-dialogs COMMAND ${Python3_EXECUTABLE} -I -B
        ${win32_source}/tests/qt-dialogs.py --helper $<TARGET_FILE:karyo-win32-dialog>
        --probe $<TARGET_FILE:karyo-win32-dialog-probe>)
    set_tests_properties(win32-native-dialogs PROPERTIES
        ENVIRONMENT "QT_QPA_PLATFORM=offscreen" SKIP_RETURN_CODE 77 TIMEOUT 300)
endif()
