// Native test adapter for the actual sketch, compiled without ESP32 SDK or hardware.
// stdout carries only the serial bytes. stderr records the fake bus transactions.
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define SWEAT_BRIDGE_TEST
#define I2C_BUFFER_LENGTH 128
#define SPI_MSBFIRST 1

static const char *fault = "";
static bool inject(const char *name) { return !strcmp(fault, name); }
static uint32_t clockMs = 0xffffff00u;
static uint32_t millis() { return clockMs; }
static void delay(unsigned n) { clockMs += n; }
static uint32_t esp_random() { return 0x7d7e0000u | (millis() & 0xffffu); }

using gpio_num_t = uint8_t;
enum { ESP_OK = 0, GPIO_MODE_INPUT, GPIO_MODE_OUTPUT, GPIO_FLOATING };
static bool levels[64]{};
static int gpio_set_level(gpio_num_t pin, unsigned value) {
  assert(pin < 64 && value <= 1);
  levels[pin] = value;
  fprintf(stderr, "level %u %u\n", unsigned(pin), value);
  return ESP_OK;
}
static int gpio_reset_pin(gpio_num_t pin) {
  fprintf(stderr, "reset %u\n", unsigned(pin));
  return ESP_OK;
}
static int gpio_set_direction(gpio_num_t pin, int mode) {
  fprintf(stderr, "%s %u\n", mode == GPIO_MODE_INPUT ? "input" : "output", unsigned(pin));
  return ESP_OK;
}
static int gpio_set_pull_mode(gpio_num_t, int mode) {
  assert(mode == GPIO_FLOATING);
  return ESP_OK;
}

static struct FakeSerial {
  int flags = 0;
  void begin(int baud) { assert(baud == 115200); }
  int available() { return 0; }
  int read() { return -1; }
  size_t write(const uint8_t *p, size_t count) {
    for (size_t i = 0; i < count; ++i)
      flags += p[i] == 0x7e;
    if (inject("expire") && flags == 4)
      clockMs += 60001;
    assert(fwrite(p, 1, count, stdout) == count);
    fflush(stdout);
    return count;
  }
} Serial;

static struct FakeWire {
  int address = 0, cursor = 0;
  bool pending = false;
  bool begin(int sda, int scl, uint32_t hz) {
    fprintf(stderr, "i2c %d %d %u\n", sda, scl, unsigned(hz));
    return !inject("init");
  }
  void setTimeOut(unsigned value) { assert(value >= 150); }
  void beginTransmission(int addr) {
    assert(!pending);
    fprintf(stderr, "address %d\n", addr);
    address = addr;
    pending = true;
  }
  size_t write(const uint8_t *p, size_t n) {
    assert(pending && n > 0 && n <= 127);
    fprintf(stderr, "i2c.tx %zu %u\n", n, unsigned(p[0]));
    return n;
  }
  void flush() {}
  int endTransmission(bool stop) {
    assert(pending);
    fprintf(stderr, "stop %d\n", int(stop));
    pending = !stop;
    return inject("nack") ? 2 : 0;
  }
  size_t requestFrom(int addr, size_t n, bool stop) {
    assert(stop && n > 0 && n <= 127 && (!pending || addr == address));
    fprintf(stderr, "i2c.rx %d %zu %s\n", addr, n, pending ? "restart" : "start");
    cursor = 0;
    pending = false;
    return inject("short") ? n - 1 : n;
  }
  int read() { return 0x7d + cursor++; }
  void end() { fprintf(stderr, "i2c.end\n"); }
} Wire;

struct SPISettings {
  uint32_t hz;
  unsigned mode;
  SPISettings(uint32_t freq, unsigned order, unsigned m) : hz(freq), mode(m) {
    assert(order == SPI_MSBFIRST);
  }
};

static struct FakeSPI {
  size_t cursor = 0;
  bool begin(int sck, int miso, int mosi, int ss) {
    assert(ss == -1);
    fprintf(stderr, "spi %d %d %d\n", sck, miso, mosi);
    return !inject("init");
  }
  void beginTransaction(SPISettings cfg) {
    cursor = 0;
    fprintf(stderr, "begin %u %u\n", unsigned(cfg.hz), cfg.mode);
  }
  void writeBytes(const uint8_t *p, size_t n) {
    assert(n > 0 && n <= 64 && !(uintptr_t(p) & 3));
    for (size_t i = n; i % 4; ++i)
      assert(!p[i]);
    fprintf(stderr, "spi.tx %zu %u\n", n, unsigned(p[0]));
  }
  void transferBytes(const uint8_t *p, uint8_t *out, size_t n) {
    assert(n > 0 && n <= 64 && !(uintptr_t(p) & 3) && !(uintptr_t(out) & 3));
    for (size_t i = 0; i < n; ++i) {
      assert(p && !p[i]);
      out[i] = uint8_t(cursor++);
    }
    fprintf(stderr, "spi.rx %zu\n", n);
  }
  void endTransaction() { fprintf(stderr, "finish\n"); }
  void end() { fprintf(stderr, "spi.end\n"); }
} SPI;

#include "../host/SweatBridge/SweatBridge.ino"

int main(int argc, char **argv) {
  if (argc > 1)
    fault = argv[1];
  setup();
  // Feed bytes individually. The counter crosses millis() rollover on longer tests.
  for (int c; (c = getchar()) != EOF;) {
    bridge.poll(clockMs);
    bridge.receive(uint8_t(c), clockMs++);
  }
  return 0;
}
