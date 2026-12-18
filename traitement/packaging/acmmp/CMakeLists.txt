# ACMMP (Xu, Kong, Tao, Pollefeys, TPAMI 2022 ; github.com/GhiXu/ACMMP, licence MIT), compilé pour
# l'application bureau (Windows, carte NVIDIA) et le banc. Remplace le CMakeLists d'origine (CUDA 8
# en dur, sm_60, FindCUDA retiré des CMake récents). Sources : variable ACMMP_SRC (dépôt d'origine,
# commit fixé dans build-desktop.yml) ; seule adaptation : compat.h (mkdir et M_PI sous Windows).
cmake_minimum_required(VERSION 3.24)
project(ACMMP LANGUAGES CXX CUDA)
set(CMAKE_CXX_STANDARD 14)
set(CMAKE_CUDA_STANDARD 14)
# Turing (RTX 20xx) à Ada (RTX 40xx) ; la RTX 3090 est en 8.6 (CUDA 13 n'a plus Pascal)
if(NOT DEFINED CMAKE_CUDA_ARCHITECTURES)
  set(CMAKE_CUDA_ARCHITECTURES 75 86 89)
endif()
find_package(OpenCV REQUIRED COMPONENTS core imgproc imgcodecs calib3d highgui)
find_package(OpenMP)
set(SRC ${ACMMP_SRC}/main.cpp ${ACMMP_SRC}/ACMMP.cpp ${ACMMP_SRC}/ACMMP.cu)
add_executable(ACMMP ${SRC})
target_include_directories(ACMMP PRIVATE ${ACMMP_SRC} ${OpenCV_INCLUDE_DIRS} ${CMAKE_CUDA_TOOLKIT_INCLUDE_DIRECTORIES})
target_include_directories(ACMMP AFTER PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/stub)
target_compile_definitions(ACMMP PRIVATE _USE_MATH_DEFINES)
target_link_libraries(ACMMP PRIVATE ${OpenCV_LIBS})
# OpenMP : pas sous MSVC (OpenMP 2.0 y refuse les indices size_t d'ACMMP ; boucles hors GPU,
# simplement séquentielles)
if(OpenMP_CXX_FOUND AND NOT MSVC)
  target_link_libraries(ACMMP PRIVATE OpenMP::OpenMP_CXX)
endif()
# compat.h (mkdir sous Windows) pour le C++ seulement ; le .cu n'utilise que M_PI
# (_USE_MATH_DEFINES), et nvcc ne supporte pas l'inclusion forcée côté MSVC
set(COMPAT ${CMAKE_CURRENT_SOURCE_DIR}/compat.h)
if(MSVC)
  target_compile_options(ACMMP PRIVATE $<$<COMPILE_LANGUAGE:CXX>:/FI${COMPAT}>)
else()
  target_compile_options(ACMMP PRIVATE $<$<COMPILE_LANGUAGE:CXX>:-include ${COMPAT}>
                                       $<$<COMPILE_LANGUAGE:CUDA>:--use_fast_math>)
endif()
