// Shared ESP32 GPIO and bus operations. Supply a validated sweat::Config.
// The serial frontend and standalone device runtime own their own control flow.
#pragma once
#ifndef SWEAT_BRIDGE_TEST
#include <Arduino.h>
#include <SPI.h>
#include <Wire.h>
#include <driver/gpio.h>
#endif
#include "bridge.h"

class EspHardware {
 public:
  static uint8_t chip() {
#if CONFIG_IDF_TARGET_ESP32
    return sweat::ESP;
#elif CONFIG_IDF_TARGET_ESP32C3
    return sweat::C3;
#elif CONFIG_IDF_TARGET_ESP32S3
    return sweat::S3;
#else
#error "Unsupported target. Review the pin policy before adding another board."
#endif
  }

  bool begin(const sweat::Config &c) {
    if (c.kind == sweat::I2C) {
      static_assert(I2C_BUFFER_LENGTH >= sweat::MAX_I2C, "Wire buffer too small");
      if (!Wire.begin(c.bus[0], c.bus[1], c.hz))
        return false;
      Wire.setTimeOut(300);
      return true;
    }
    // Set CS idle high before interrupting the peripheral's clock/data pins.
    if (!pin(c.bus[2], 1))
      return false;
    const int8_t miso = c.bus[3] == sweat::NONE ? -1 : int8_t(c.bus[3]);
    return SPI.begin(c.bus[0], miso, c.bus[1], -1);
  }

  bool pin(uint8_t n, uint8_t level) {
    if (!sweat::allowed(chip(), n) || level > 1)
      return false;
    const gpio_num_t p = gpio_num_t(n);
    const uint64_t bit = uint64_t(1) << n;
    if (outputs & bit)
      return gpio_set_level(p, level) == ESP_OK;
    outputs |= bit;
    return gpio_reset_pin(p) == ESP_OK && gpio_set_level(p, level) == ESP_OK &&
           gpio_set_direction(p, GPIO_MODE_OUTPUT) == ESP_OK;
  }

  void end(const sweat::Config &c) {
    if (c.kind == sweat::I2C) {
      Wire.end();
    } else {
      if (outputs & (uint64_t(1) << c.bus[2]))
        gpio_set_level(gpio_num_t(c.bus[2]), 1);
      SPI.end();
    }
    for (unsigned i = 0; i < 4u + c.count; ++i) {
      uint8_t n = i < 4 ? c.bus[i] : c.aux[i - 4];
      if (n == sweat::NONE || (i >= 4 && !(outputs & (uint64_t(1) << n))))
        continue;
      gpio_set_direction(gpio_num_t(n), GPIO_MODE_INPUT);
      gpio_set_pull_mode(gpio_num_t(n), GPIO_FLOATING);
    }
    outputs = 0;
  }

  bool transfer(const sweat::Config &c, const uint8_t *data, size_t tx, uint8_t *result, size_t rx) {
    if (!c.permits(tx, rx) || (tx && !data) || (rx && !result))
      return false;
    if (c.kind == sweat::I2C) {
      if (tx) {
        Wire.beginTransmission(c.address);
        if (Wire.write(data, tx) != tx) {
          Wire.flush();
          Wire.endTransmission(true);
          return false;
        }
        // On ESP32 a no-stop write is committed by the following requestFrom.
        if (Wire.endTransmission(rx == 0) != 0)
          return false;
      }
      if (rx) {
        if (Wire.requestFrom(c.address, rx, true) != rx)
          return false;
        for (size_t i = 0; i < rx; ++i) {
          int v = Wire.read();
          if (v < 0)
            return false;
          result[i] = uint8_t(v);
        }
      }
      return true;
    }
    SPI.beginTransaction(SPISettings(c.hz, SPI_MSBFIRST, c.mode));
    bool ok = pin(c.bus[2], 0);
    if (ok) {
      // The ESP32 Arduino HAL reads whole uint32_t words. A packed record or a
      // serial payload can start at any byte and need not include end padding.
      uint32_t words[16];
      uint8_t *block = reinterpret_cast<uint8_t *>(words);
      for (size_t offset = 0; offset < tx; offset += sizeof(words)) {
        const size_t count = tx - offset < sizeof(words) ? tx - offset : sizeof(words);
        words[(count - 1) / 4] = 0;
        memcpy(block, data + offset, count);
        SPI.writeBytes(block, count);
      }
      // A null transmit buffer clocks ones. Supply explicit zero bytes.
      static const uint32_t zeros[16] = {};
      for (size_t offset = 0; offset < rx; offset += sizeof(words)) {
        const size_t count = rx - offset < sizeof(words) ? rx - offset : sizeof(words);
        SPI.transferBytes(reinterpret_cast<const uint8_t *>(zeros), block, count);
        memcpy(result + offset, block, count);
      }
    }
    ok = pin(c.bus[2], 1) && ok;
    SPI.endTransaction();
    return ok;
  }

 private:
  uint64_t outputs = 0;
};
