/* ACMMP sous Windows : mkdir(chemin, mode) POSIX -> _mkdir(chemin) ; M_PI. */
#pragma once
#ifndef _USE_MATH_DEFINES
#define _USE_MATH_DEFINES
#endif
#include <cmath>
#ifdef _WIN32
#include <direct.h>
#include <sys/stat.h>
#define mkdir(chemin, mode) _mkdir(chemin)
#endif
