/* CUDA 13 n'a plus cuda_texture_types.h (références de textures retirées). ACMMP l'inclut mais
   n'utilise que des objets de texture (cudaTextureObject_t, dans les en-têtes courants). Ce dossier
   est placé APRÈS ceux de CUDA : avec un CUDA plus ancien, le vrai fichier reste utilisé. */
#pragma once
#include <cuda_runtime_api.h>
