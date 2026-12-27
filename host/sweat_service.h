/* Sweat service provider ABI, version 1. Host-native C calling convention.
 * Build a trusted shared library exporting exactly this named function.
 * The two names are NUL-terminated ASCII. Both buffers are host-owned and
 * valid only for the duration of this synchronous call. Binary input and
 * output may contain zero bytes. Never retain a pointer or a running worker
 * after the call. The host may unload the library on context exit.
 */
#ifndef SWEAT_SERVICE_H
#define SWEAT_SERVICE_H

#include <stdint.h>

#define SWEAT_SERVICE_ABI 1u
#define SWEAT_SERVICE_MAX_BYTES 8388608u

#if defined(_WIN32)
#  define SWEAT_SERVICE_EXPORT __declspec(dllexport)
#  define SWEAT_SERVICE_CALL __cdecl
#elif defined(__GNUC__) || defined(__clang__)
#  define SWEAT_SERVICE_EXPORT __attribute__((visibility("default")))
#  define SWEAT_SERVICE_CALL
#else
#  define SWEAT_SERVICE_EXPORT
#  define SWEAT_SERVICE_CALL
#endif

enum sweat_service_status {
    SWEAT_OK = 0,
    SWEAT_DENIED = 1,
    SWEAT_INVALID = 2,
    SWEAT_NOT_FOUND = 3,
    SWEAT_EXISTS = 4,
    SWEAT_TOO_LARGE = 5,
    SWEAT_IO_ERROR = 6,
    SWEAT_BUSY = 7,
    SWEAT_PROVIDER_ERROR = 8
};

#ifdef __cplusplus
extern "C" {
#endif

/* Write at most capacity bytes. Set *output_size on success.
 * All errors discard the output buffer. Catch exceptions inside the library.
 */
SWEAT_SERVICE_EXPORT uint32_t SWEAT_SERVICE_CALL sweat_service_v1(
    const char *interface_name,
    const char *method,
    uint32_t event,
    const uint8_t *input,
    uint32_t input_size,
    uint8_t *output,
    uint32_t capacity,
    uint32_t *output_size
);

#ifdef __cplusplus
}
#endif
#endif
