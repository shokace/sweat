// Only this trusted test shim and the actual Arduino header are compiled.
// The data supplied by the test is always a read-only instruction array.
#include "../host/SweatDevice/compute.h"

extern "C" uint32_t check_compute(const uint8_t *code, uint32_t size, uint32_t entry,
                                  uint32_t a, uint32_t b, uint8_t *memory, uint32_t span,
                                  uint32_t *remaining, uint32_t *result) {
  uint32_t flags = 0;
  if (sweat::validateCompute(code, size, span))
    flags |= 1;
  if (sweat::computeEntry(code, size, entry))
    flags |= 2;
  // Deliberately test the runtime guards even when the preflight rejected data.
  if (sweat::compute(code, size, entry, a, b, memory, span, *remaining, *result))
    flags |= 4;
  return flags;
}
