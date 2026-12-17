get_filename_component(macos_source "${CMAKE_CURRENT_LIST_DIR}/../integrations/macos" ABSOLUTE)
install(DIRECTORY "${macos_source}/karyo_macos" DESTINATION ${CMAKE_INSTALL_LIBEXECDIR}/karyo/macos
    COMPONENT darling-core-runtime FILES_MATCHING PATTERN "*.py" PATTERN "__pycache__" EXCLUDE)
install(FILES "${macos_source}/../../LICENSE" "${macos_source}/README.md"
    DESTINATION ${CMAKE_INSTALL_DATADIR}/doc/karyo-darling-core COMPONENT darling-core-runtime)
if(BUILD_TESTING)
    find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
    add_test(NAME macos-launch-policy COMMAND ${Python3_EXECUTABLE} -m unittest discover -s ${macos_source}/tests -v)
    add_test(NAME macos-process-streams COMMAND ${Python3_EXECUTABLE} -B ${macos_source}/tests/test_process_streams.py -v)
    add_test(NAME macos-swift-source-inputs COMMAND ${Python3_EXECUTABLE} -m unittest discover -s ${macos_source}/runtime/tests -v)
    set_tests_properties(macos-swift-source-inputs PROPERTIES ENVIRONMENT "PYTHONDONTWRITEBYTECODE=1")
    set_tests_properties(macos-launch-policy PROPERTIES ENVIRONMENT "PYTHONDONTWRITEBYTECODE=1")
endif()

# Configure the CLI even when the optional Qt frontend is disabled.
if(TARGET Karyo::Style OR PROJECT_IS_TOP_LEVEL)
    add_subdirectory("${macos_source}/picker" "${CMAKE_CURRENT_BINARY_DIR}/macos-picker")
endif()
