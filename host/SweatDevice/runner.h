// Standalone SWTIO1 stream reader. The caller retains the immutable mapped image.
// All loads are byte-based because variable-length sections need not be aligned.
#pragma once

#include "bridge.h"
#include "compute.h"

namespace sweat {

class Runner {
 public:
  static constexpr uint32_t Capacity = 1u << 20;
  static constexpr uint32_t Address = 0x300000;
  Config config{};
  uint8_t memory[32768]{};
  uint32_t span = 0, period = 0, result = 0, remaining = 0;
  uint32_t step = 0, documentOffset = 0;

  // Validate every record and all resource budgets before a bus can be claimed.
  // The portable snapshot is opaque here. Check its envelope and metadata offsets.
  bool validate(const uint8_t *image, size_t capacity, uint8_t chip) {
    ready = false;
    step = documentOffset = result = remaining = 0;
    if (!image || capacity < 64 || memcmp(image, "SWTIO1\r\n", 8))
      return false;
    const uint32_t total = get32(image + 8);
    if (total < 64 || total > Capacity || total > capacity ||
        (total != capacity && capacity != Capacity) || get32(image + 12) != chip ||
        checksum(image, total - 4) != get32(image + total - 4))
      return false;
    for (size_t i = total; i < capacity; ++i)
      if (image[i] != 0xff)
        return false;
    const uint32_t configBytes = get32(image + 16);
    operations = get32(image + 20);
    scriptBytes = get32(image + 24);
    codeBytes = get32(image + 28);
    const uint32_t initialBytes = get32(image + 32);
    span = get32(image + 36);
    a = get32(image + 40);
    b = get32(image + 44);
    const uint32_t portableBytes = get32(image + 48);
    period = get32(image + 52);
    documentOffset = get32(image + 56);
    // Widen before summing so wrapped lengths never lead to pointer arithmetic.
    if (64ull + configBytes + initialBytes + codeBytes + scriptBytes + portableBytes != total ||
        !operations || operations > 8192 || scriptBytes < operations * 16 ||
        span > sizeof(memory) || initialBytes > span || codeBytes > 65536 || codeBytes % 16 ||
        (period && (period < 50 || period > 3600000)) || portableBytes <= 64 ||
        documentOffset >= portableBytes - 64 || !config.decode(image + 60, configBytes, chip))
      return false;
    const uint8_t *initial = image + 60 + configBytes;
    code = initial + initialBytes;
    script = code + codeBytes;
    const uint8_t *portable = script + scriptBytes;
    if (memcmp(portable, "SWT5:MODULES:v1!", 16) || get32(portable + 16) || get32(portable + 20) ||
        get32(portable + 24) != portableBytes - 64 || get32(portable + 28) ||
        !validateCompute(code, codeBytes, span))
      return false;

    const uint32_t cap = config.kind == I2C ? MAX_I2C : MAX_SPI;
    uint64_t bytes = 0, transfers = 0;
    uint32_t pauses = 0, invocations = 0, pos = 0;
    for (step = 0; step < operations; ++step) {
      Record r;
      if (!next(pos, r) || documentOffset >= portableBytes - 64)
        return false;
      switch (r.op) {
        case Pin:
          if (r.size || r.x >= config.count || r.y > 1)
            return false;
          break;
        case Pause:
          if (r.size || !r.x || r.x > 1000000 || r.y)
            return false;
          pauses += r.x;
          break;
        case Send:
          if (r.x || r.y || !config.permits(r.size, 0))
            return false;
          ++transfers;
          bytes += r.size;
          break;
        case Transfer:
          if (!within(r) || !config.permits(r.size, r.y))
            return false;
          ++transfers;
          bytes += r.size + r.y;
          break;
        case Expect: {
          if (!within(r) || r.y > cap || r.size != 2 * r.y)
            return false;
          uint8_t any = 0;
          for (uint32_t i = 0; i < r.y; ++i)
            any |= r.payload[r.y + i];
          if (!any)
            return false;
          break;
        }
        case SendMem:
          if (r.size || !within(r) || !config.permits(r.y, 0))
            return false;
          ++transfers;
          bytes += r.y;
          break;
        case Repeat:
          if (!r.x || r.y || !config.permits(r.size, 0))
            return false;
          transfers += 1ull + (r.x - 1) / (cap / r.size);
          bytes += uint64_t(r.x) * r.size;
          break;
        case Invoke:
          if (r.size || r.y || !computeEntry(code, codeBytes, r.x))
            return false;
          ++invocations;
          break;
        default:
          return false;
      }
      if (pauses > 5000000 || transfers > 4096 || bytes > (2u << 20) || invocations > 128)
        return false;
    }
    if (pos != scriptBytes)
      return false;
    memset(memory, 0, span);
    memcpy(memory, initial, initialBytes);
    ready = true;
    return true;
  }

  // A failed operation stops this session. Earlier physical effects cannot be undone.
  // A successful cycle retains memory and resets the compute budget on the next run.
  template <class Hardware, class Wait> bool run(Hardware &hardware, Wait waitUs) {
    if (!ready)
      return false;
    ready = false;
    remaining = 200000;
    result = 0;
    uint32_t pos = 0;
    for (step = 0; step < operations; ++step) {
      Record r;
      if (!next(pos, r))
        return false;
      switch (r.op) {
        case Pin:
          if (!hardware.pin(config.aux[r.x], r.y))
            return false;
          break;
        case Pause:
          waitUs(r.x);
          break;
        case Send:
          if (!hardware.transfer(config, r.payload, r.size, nullptr, 0))
            return false;
          break;
        case Transfer:
          if (!hardware.transfer(config, r.payload, r.size, memory + r.x, r.y))
            return false;
          break;
        case Expect:
          for (uint32_t i = 0; i < r.y; ++i)
            if ((memory[r.x + i] ^ r.payload[i]) & r.payload[r.y + i])
              return false;
          break;
        case SendMem:
          if (!hardware.transfer(config, memory + r.x, r.y, nullptr, 0))
            return false;
          break;
        case Repeat:
          if (!repeat(hardware, r))
            return false;
          break;
        case Invoke:
          if (!compute(code, codeBytes, r.x, a, b, memory, span, remaining, result))
            return false;
          break;
        default:
          return false;
      }
    }
    ready = true;
    return true;
  }

 private:
  enum Opcode : uint8_t {
    Pin = 71, Pause = 72, Send = 73, Transfer = 74, Expect = 75,
    SendMem = 76, Repeat = 77, Invoke = 78
  };
  struct Record {
    uint8_t op;
    uint16_t size;
    uint32_t x, y;
    const uint8_t *payload;
  };
  const uint8_t *code = nullptr, *script = nullptr;
  uint32_t operations = 0, scriptBytes = 0, codeBytes = 0, a = 0, b = 0;
  uint8_t scratch[MAX_SPI];
  bool ready = false;

  bool next(uint32_t &pos, Record &r) {
    if (pos > scriptBytes || scriptBytes - pos < 16)
      return false;
    const uint8_t *p = script + pos;
    r.op = p[0];
    r.size = get16(p + 2);
    r.x = get32(p + 4);
    r.y = get32(p + 8);
    documentOffset = get32(p + 12);
    r.payload = p + 16;
    if (p[1] || r.size > scriptBytes - pos - 16)
      return false;
    pos += 16 + r.size;
    return true;
  }

  bool within(const Record &r) const {
    return r.y && r.x <= span && r.y <= span - r.x;
  }

  template <class Hardware> bool repeat(Hardware &hardware, const Record &r) {
    const uint32_t cap = config.kind == I2C ? MAX_I2C : MAX_SPI;
    const uint32_t copies = cap / r.size;
    const uint32_t full = (r.x < copies ? r.x : copies) * r.size;
    memcpy(scratch, r.payload, r.size);
    for (uint32_t n = r.size; n < full; n += n) {
      const uint32_t left = full - n;
      memcpy(scratch + n, scratch, left < n ? left : n);
    }
    for (uint32_t count = r.x; count;) {
      const uint32_t amount = count < copies ? count : copies;
      if (!hardware.transfer(config, scratch, amount * r.size, nullptr, 0))
        return false;
      count -= amount;
    }
    return true;
  }
};

}  // namespace sweat
