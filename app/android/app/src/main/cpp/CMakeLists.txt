cmake_minimum_required(VERSION 3.22.1)
project(halo_stack_nativo C)

# liblc3 (Google, Apache 2.0): decodifica el audio del microfono de Halo
add_subdirectory(../../../../../native/liblc3 ${CMAKE_BINARY_DIR}/liblc3)
