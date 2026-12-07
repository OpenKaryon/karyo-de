cmake_minimum_required(VERSION 3.21)
project(KaryoVMwareControl VERSION 0.1.0 LANGUAGES NONE)
include(GNUInstallDirs)
include(CTest)
install(PROGRAMS control.py DESTINATION ${CMAKE_INSTALL_BINDIR}
    RENAME karyo-vmware COMPONENT vmware-control-runtime)
install(FILES README.md copyright DESTINATION ${CMAKE_INSTALL_DATADIR}/doc/karyo-vmware-control
    COMPONENT vmware-control-runtime)
if(BUILD_TESTING)
    find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
    add_test(NAME vmware-control COMMAND ${Python3_EXECUTABLE} -B -m unittest discover
        -s ${CMAKE_CURRENT_SOURCE_DIR}/tests -v)
endif()
