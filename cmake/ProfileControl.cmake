if(TARGET karyo-profile-control)
    return()
endif()
set(shell_dir "${PROJECT_SOURCE_DIR}/shell/src")
add_library(karyo-profile-control STATIC
    ${shell_dir}/profilecontrol.cpp ${shell_dir}/profilecontrol.h)
target_include_directories(karyo-profile-control PUBLIC ${shell_dir})
target_link_libraries(karyo-profile-control PUBLIC Qt6::Core)
if(BUILD_TESTING)
    add_executable(karyo-profile-control-test ${PROJECT_SOURCE_DIR}/tests/profilecontroltest.cpp)
    target_link_libraries(karyo-profile-control-test PRIVATE karyo-profile-control Qt6::Test)
    add_test(NAME profile-command-lifecycle COMMAND karyo-profile-control-test)
    set_tests_properties(profile-command-lifecycle PROPERTIES TIMEOUT 20)
endif()


