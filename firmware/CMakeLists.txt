cmake_minimum_required(VERSION 3.16)

# Version from software tags (vX.Y.Z) only; hardware tags (hw-*) share the repo.
execute_process(
    COMMAND git describe --always --tags --dirty --match "v[0-9]*"
    WORKING_DIRECTORY ${CMAKE_CURRENT_LIST_DIR}
    OUTPUT_VARIABLE PAGER_GIT_VER
    OUTPUT_STRIP_TRAILING_WHITESPACE
    ERROR_QUIET)
if(PAGER_GIT_VER)
    set(PROJECT_VER "${PAGER_GIT_VER}")
endif()

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(school_pager)
