// Exercise the exact device parser and runner without opening any hardware.
#include "../host/SweatDevice/runner.h"

namespace {
struct Fake {
  uint32_t *stats, *events;
  uint32_t failAt;

  bool record(uint32_t kind, uint32_t x, uint32_t y, uint32_t digest) {
    const uint32_t i = stats[7]++;
    if (i < 32) {
      events[4 * i] = kind;
      events[4 * i + 1] = x;
      events[4 * i + 2] = y;
      events[4 * i + 3] = digest;
    }
    return stats[7] != failAt;
  }

  bool pin(uint8_t n, uint8_t level) { return record(1, n, level, 0); }

  bool transfer(const sweat::Config &cfg, const uint8_t *data, size_t tx,
                uint8_t *result, size_t rx) {
    if (!cfg.permits(tx, rx) || (tx && !data) || (rx && !result))
      return false;
    stats[8] += uint32_t(tx);
    stats[9] += uint32_t(rx);
    if (!record(3, uint32_t(tx), uint32_t(rx), sweat::checksum(data, tx)))
      return false;
    for (size_t i = 0; i < rx; ++i)
      result[i] = uint8_t(0xa0 + i);
    return true;
  }
};
}  // namespace

extern "C" uint32_t device_run(const uint8_t *image, size_t capacity, uint8_t chip,
                               uint32_t runs, uint32_t failAt, uint32_t *stats,
                               uint32_t *events, uint8_t *memory) {
  static sweat::Runner runtime;
  Fake device{stats, events, failAt};
  auto wait = [&](uint32_t us) { device.record(2, us, 0, 0); };
  if (!runtime.validate(image, capacity, chip))
    return runtime.run(device, wait) ? 3 : 0;
  bool ok = true;
  for (uint32_t i = 0; i < runs && ok; ++i)
    ok = runtime.run(device, wait);
  stats[0] = runtime.period;
  stats[1] = runtime.step;
  stats[2] = runtime.documentOffset;
  stats[3] = runtime.result;
  stats[4] = runtime.remaining;
  stats[5] = runtime.span;
  if (!ok) {
    const uint32_t before = stats[7];
    if (runtime.run(device, wait) || stats[7] != before)
      return 3;
  }
  memcpy(memory, runtime.memory, runtime.span);
  return ok ? 2 : 1;
}
