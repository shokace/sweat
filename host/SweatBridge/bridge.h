// Generic, single-session Sweat serial transport. No dynamic allocation or pin defaults.
#pragma once

#include <stddef.h>
#include <stdint.h>
#include <string.h>

namespace sweat {
enum : uint8_t { ESP = 1, C3 = 2, S3 = 3, NONE = 255 };
enum : uint8_t { I2C = 1, SPI_BUS = 2 };
enum : uint8_t { HELLO = 1, CONFIGURE = 2, SET_PIN = 3, TRANSFER = 4, RELEASE = 5 };
enum : uint8_t {
  OK = 0, BUSY = 1, BAD_SESSION = 2, BAD_SEQUENCE = 3, BAD_CONFIG = 4, BAD_PIN = 5,
  BAD_TRANSFER = 6, IO_ERROR = 7, BAD_COMMAND = 8
};
constexpr size_t MAX_SPI = 4096, MAX_I2C = 127, MAX_AUX = 8, HEADER = 15;
constexpr size_t MAX_PAYLOAD = MAX_SPI + 2, FRAME = HEADER + MAX_PAYLOAD + 4;
constexpr uint32_t IDLE_MS = 60000;
constexpr uint8_t END_FRAME = 0x7e, ESC = 0x7d;

inline uint16_t get16(const uint8_t *p) {
  return uint16_t(p[0]) | (uint16_t(p[1]) << 8);
}
inline uint32_t get32(const uint8_t *p) {
  return uint32_t(get16(p)) | (uint32_t(get16(p + 2)) << 16);
}
inline void put16(uint8_t *p, uint16_t n) {
  p[0] = uint8_t(n);
  p[1] = uint8_t(n >> 8);
}
inline void put32(uint8_t *p, uint32_t n) {
  put16(p, uint16_t(n));
  put16(p + 2, uint16_t(n >> 16));
}

inline uint32_t checksum(const uint8_t *p, size_t count) {
  uint32_t result = 0xffffffffu;
  while (count--) {
    result ^= *p++;
    for (unsigned bit = 0; bit < 8; ++bit)
      result = (result >> 1) ^ ((result & 1) ? 0xedb88320u : 0u);
  }
  return ~result;
}

inline bool allowed(uint8_t chip, uint8_t pin) {
  switch (chip) {
    case ESP:
      return pin == 4 || pin == 13 || pin == 14 || pin == 18 || pin == 19 ||
             (pin >= 21 && pin <= 23) || (pin >= 25 && pin <= 27) || pin == 32 || pin == 33;
    case C3:
      return pin <= 1 || (pin >= 3 && pin <= 7) || pin == 10;
    case S3:
      return pin == 1 || pin == 2 || (pin >= 4 && pin <= 18) || pin == 21 || pin == 47;
    default:
      return false;
  }
}

struct Config {
  uint8_t kind, address, mode, bus[4], count, aux[MAX_AUX];
  uint32_t hz;

  bool permits(size_t tx, size_t rx) const {
    const size_t limit = kind == I2C ? MAX_I2C : (kind == SPI_BUS ? MAX_SPI : 0);
    return (tx || rx) && tx <= limit && rx <= limit - tx &&
           !(rx && kind == SPI_BUS && bus[3] == NONE);
  }

  bool decode(const uint8_t *data, size_t length, uint8_t chip) {
    if (length < 12 || data[11] > MAX_AUX || length != size_t(12 + data[11]))
      return false;
    kind = data[0];
    address = data[1];
    mode = data[2];
    hz = get32(data + 3);
    memcpy(bus, data + 7, 4);
    count = data[11];
    memcpy(aux, data + 12, count);
    if (kind == I2C) {
      if (address < 8 || address > 0x77 || mode || hz < 10000 || hz > 400000 ||
          bus[2] != NONE || bus[3] != NONE)
        return false;
    } else if (kind == SPI_BUS) {
      if (address || mode > 3 || hz < 100000 || hz > 20000000)
        return false;
    } else {
      return false;
    }
    uint64_t used = 0;
    for (unsigned i = 0; i < 4u + count; ++i) {
      const uint8_t pin = i < 4 ? bus[i] : aux[i - 4];
      if ((kind == I2C && (i == 2 || i == 3)) || (i == 3 && pin == NONE))
        continue;
      if (!allowed(chip, pin) || (used & (uint64_t(1) << pin)))
        return false;
      used |= uint64_t(1) << pin;
    }
    return true;
  }
};

// HAL supplies the chip identity, timer-independent randomness, bus, pins and serial writes.
// The host cannot select arbitrary GPIO after CONFIGURE, only indices into the declared aux list.
template <class HAL> class Bridge {
 public:
  explicit Bridge(HAL &device) : hal(device) {}

  void poll(uint32_t now) {
    if (ticket && uint32_t(now - activity) >= IDLE_MS)
      close();
  }

  void receive(uint8_t byte, uint32_t now) {
    if (byte == END_FRAME) {
      if (started && !escape && !discard && used >= HEADER + 4)
        handle(now);
      started = true;
      discard = escape = false;
      used = 0;
      return;
    }
    if (!started || discard)
      return;
    if (escape) {
      byte ^= 0x20;
      escape = false;
      if (byte != ESC && byte != END_FRAME) {
        discard = true;
        return;
      }
    } else if (byte == ESC) {
      escape = true;
      return;
    }
    if (used == FRAME) {
      discard = true;
      return;
    }
    input[used++] = byte;
  }

 private:
  HAL &hal;
  Config config{};
  alignas(4) uint8_t input[FRAME];
  alignas(4) uint8_t output[FRAME];
  uint8_t chunk[128], nonce[8]{};
  size_t used = 0, filled = 0;
  bool started = false, escape = false, discard = false, configured = false;
  uint32_t ticket = 0, expected = 1, activity = 0;

  void close() {
    if (configured)
      hal.end(config);
    ticket = 0;
    expected = 1;
    configured = false;
  }

  void sendByte(uint8_t b) {
    chunk[filled++] = b;
    if (filled == sizeof(chunk)) {
      hal.send(chunk, filled);
      filled = 0;
    }
  }

  void reply(uint8_t status, size_t size = 0) {
    memcpy(output, input, HEADER);
    output[4] |= 0x80;
    if (input[4] == HELLO && status == OK)
      put32(output + 9, ticket);
    put16(output + 13, uint16_t(size + 1));
    output[HEADER] = status;
    const size_t n = HEADER + size + 1;
    put32(output + n, checksum(output, n));
    sendByte(END_FRAME);
    for (size_t i = 0; i < n + 4; ++i) {
      uint8_t b = output[i];
      if (b == END_FRAME || b == ESC) {
        sendByte(ESC);
        b ^= 0x20;
      }
      sendByte(b);
    }
    sendByte(END_FRAME);
    if (filled) {
      hal.send(chunk, filled);
      filled = 0;
    }
  }

  void handle(uint32_t now) {
    const uint8_t op = input[4];
    const uint32_t seq = get32(input + 5), session = get32(input + 9);
    const size_t len = get16(input + 13);
    if (memcmp(input, "SWB1", 4) || (op & 0x80) || used != HEADER + len + 4 ||
        get32(input + used - 4) != checksum(input, used - 4))
      return;
    poll(now);
    const uint8_t *data = input + HEADER;
    uint8_t *answer = output + HEADER + 1;
    if (op == HELLO) {
      if (session || seq || len != sizeof(nonce))
        return;
      if (configured)
        return reply(BUSY);
      if (!ticket || memcmp(nonce, data, sizeof(nonce))) {
        memcpy(nonce, data, sizeof(nonce));
        ticket = hal.randomId();
        if (!ticket)
          return;
        expected = 1;
      }
      activity = now;
      memcpy(answer, nonce, sizeof(nonce));
      answer[8] = hal.chip();
      answer[9] = MAX_I2C;
      put16(answer + 10, MAX_SPI);
      answer[12] = MAX_AUX;
      memset(answer + 13, 0, 8);
      for (uint8_t pin = 0; pin < 64; ++pin)
        if (allowed(hal.chip(), pin))
          answer[13 + pin / 8] |= uint8_t(1u << (pin % 8));
      return reply(OK, 21);
    }
    if (!ticket || ticket != session)
      return reply(BAD_SESSION);
    if (seq != expected || !seq)
      return reply(BAD_SEQUENCE);
    ++expected;
    activity = now;
    if (op == RELEASE && len == 0) {
      if (configured) {
        hal.end(config);
        configured = false;
      }
      reply(OK);
      close();
      return;
    }
    if (op == CONFIGURE) {
      if (configured || !config.decode(data, len, hal.chip()))
        return reply(BAD_CONFIG);
      if (!hal.begin(config)) {
        hal.end(config);
        return reply(IO_ERROR);
      }
      configured = true;
      return reply(OK);
    }
    if (!configured)
      return reply(BAD_CONFIG);
    if (op == SET_PIN) {
      if (len != 2 || data[0] >= config.count || data[1] > 1)
        return reply(BAD_PIN);
      return reply(hal.pin(config.aux[data[0]], data[1]) ? OK : IO_ERROR);
    }
    if (op == TRANSFER) {
      if (len < 2)
        return reply(BAD_TRANSFER);
      const size_t tx = len - 2, rx = get16(data);
      if (!config.permits(tx, rx))
        return reply(BAD_TRANSFER);
      if (!hal.transfer(config, data + 2, tx, answer, rx))
        return reply(IO_ERROR);
      return reply(OK, rx);
    }
    reply(BAD_COMMAND);
  }
};
}  // namespace sweat
