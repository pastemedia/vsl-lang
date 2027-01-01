/* VSL — Video Styling Language C ABI Header (v0.1.0) */
#ifndef VSL_SDK_H
#define VSL_SDK_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    int64_t num;
    int64_t den;
} VslRational;

typedef enum {
    VSL_OK = 0,
    VSL_ERR_LEX = 1,
    VSL_ERR_PARSE = 2,
    VSL_ERR_SEMANTIC = 3,
    VSL_ERR_ASSET = 4,
    VSL_ERR_UNSUPPORTED = 5
} VslStatus;

/* Return exact frame time n * fps.den / fps.num */
VslRational vsl_frame_time(uint64_t frame_index, VslRational fps);

/* Compile UTF-8 VSL source to JSON VIR string (caller frees with vsl_free_string) */
char* vsl_compile_to_vir_json(const char* utf8_source, VslStatus* out_status);

void vsl_free_string(char* ptr);

#ifdef __cplusplus
}
#endif

#endif /* VSL_SDK_H */
