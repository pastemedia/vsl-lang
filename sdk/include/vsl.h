/* VSL — Video Styling Language C ABI Header (v0.3.0) */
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

typedef int32_t VslStatus;

enum {
    VSL_OK = 0,
    VSL_ERR_UTF8 = 1,
    VSL_ERR_NULL_PTR = 2,
    VSL_ERR_COMPILE = 3,
    VSL_ERR_INTERNAL = 4,
    VSL_ERR_UNSUPPORTED = 5,

    /* Legacy v0.1 status aliases */
    VSL_ERR_LEX = 1,
    VSL_ERR_PARSE = 2,
    VSL_ERR_SEMANTIC = 3,
    VSL_ERR_ASSET = 4
};

/* Return exact frame time n * fps.den / fps.num (or {0, 1} if fps <= 0) */
VslRational vsl_frame_time(uint64_t frame_index, VslRational fps);

/* Compile UTF-8 VSL source to JSON VIR string (caller frees with vsl_free_string) */
char* vsl_compile_to_vir_json(const char* utf8_source, VslStatus* out_status);

void vsl_free_string(char* ptr);

#ifdef __cplusplus
}
#endif

#endif /* VSL_SDK_H */
