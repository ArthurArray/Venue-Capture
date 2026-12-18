# ACMMP (Xu, Kong, Tao, Pollefeys, TPAMI 2022 ; github.com/GhiXu/ACMMP, licence MIT), compilé pour
# l'application bureau (Windows, carte NVIDIA) et le banc. Remplace le CMakeLists d'origine (CUDA 8
# en dur, sm_60, FindCUDA retiré des CMake récents). Sources : variable ACMMP_SRC (dépôt d'origine,
# commit fixé dans build-desktop.yml) ; seule adaptation : compat.h (mkdir et M_PI sous Windows).
cmake_minimum_required(VERSION 3.24)
project(ACMMP LANGUAGES CXX CUDA)
set(CMAKE_CXX_STANDARD 14)
set(CMAKE_CUDA_STANDARD 14)
# Pascal (GTX 10xx) à Ada (RTX 40xx) ; la RTX 3090 est en 8.6
if(NOT DEFINED CMAKE_CUDA_ARCHITECTURES)
  set(CMAKE_CUDA_ARCHITECTURES 61 75 86 89)
endif()
find_package(OpenCV REQUIRED COMPONENTS core imgproc imgcodecs calib3d highgui)
find_package(OpenMP)
set(SRC ${ACMMP_SRC}/main.cpp ${ACMMP_SRC}/ACMMP.cpp ${ACMMP_SRC}/ACMMP.cu)
add_executable(ACMMP ${SRC})
target_include_directories(ACMMP PRIVATE ${ACMMP_SRC} ${OpenCV_INCLUDE_DIRS} ${CMAKE_CUDA_TOOLKIT_INCLUDE_DIRECTORIES})
target_compile_definitions(ACMMP PRIVATE _USE_MATH_DEFINES)
target_link_libraries(ACMMP PRIVATE ${OpenCV_LIBS})
if(OpenMP_CXX_FOUND)
  target_link_libraries(ACMMP PRIVATE OpenMP::OpenMP_CXX)
endif()
set(COMPAT ${CMAKE_CURRENT_SOURCE_DIR}/compat.h)
if(MSVC)
  target_compile_options(ACMMP PRIVATE $<$<COMPILE_LANGUAGE:CXX>:/FI${COMPAT}>
                                       $<$<COMPILE_LANGUAGE:CUDA>:-Xcompiler=/FI${COMPAT}>)
else()
  target_compile_options(ACMMP PRIVATE $<$<COMPILE_LANGUAGE:CXX>:-include ${COMPAT}>
                                       $<$<COMPILE_LANGUAGE:CUDA>:-include ${COMPAT}>
                                       $<$<COMPILE_LANGUAGE:CUDA>:--use_fast_math>)
endif()
