/* A diagnostic shared library. It does not open files or call OS services. */
#include "sweat_service.h"
#include <string.h>

static void little32(uint8_t *out, uint32_t v) {
    for (unsigned i = 0; i != 4; ++i) out[i] = (uint8_t)(v >> (8u * i));
}

SWEAT_SERVICE_EXPORT uint32_t SWEAT_SERVICE_CALL sweat_service_v1(
    const char *interface_name, const char *method, uint32_t event,
    const uint8_t *input, uint32_t size,
    uint8_t *output, uint32_t capacity, uint32_t *output_size) {
    static uint32_t counter;
    if (strcmp(interface_name, "test.bytes")) return SWEAT_DENIED;
    if (!strcmp(method, "tag")) {
        if (capacity < 4 || size > capacity - 4) return SWEAT_TOO_LARGE;
        little32(output, event);
        if (size) memcpy(output + 4, input, size);
        *output_size = 4 + size;
        return SWEAT_OK;
    }
    if (!strcmp(method, "count")) {
        if (capacity < 4) return SWEAT_TOO_LARGE;
        little32(output, ++counter);
        *output_size = 4;
        return SWEAT_OK;
    }
    if (!strcmp(method, "empty")) {
        *output_size = 0;
        return SWEAT_OK;
    }
    /* Malformed provider replies with no actual out-of-bounds accesses. */
    if (!strcmp(method, "oversized")) {
        *output_size = capacity + 1;
        return SWEAT_OK;
    }
    if (capacity) output[0] = 0xab;
    *output_size = capacity ? 1 : 0;
    if (!strcmp(method, "failure")) return SWEAT_IO_ERROR;
    return UINT32_MAX;
}
