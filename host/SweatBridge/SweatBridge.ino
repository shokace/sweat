// Sweat generic serial bridge for Espressif Arduino core 4.0.0.
// Initializing the serial port has no bus or auxiliary GPIO side effects.
#ifndef SWEAT_BRIDGE_TEST
#include <esp_random.h>
#endif
#include "esp_hardware.h"

class SerialHardware : public EspHardware {
 public:
  static uint32_t randomId() { return esp_random(); }
  static void send(const uint8_t *p, size_t n) { Serial.write(p, n); }
};

static SerialHardware hardware;
static sweat::Bridge<SerialHardware> bridge(hardware);

void setup() { Serial.begin(115200); }

void loop() {
  bridge.poll(millis());
  for (int i = 0; i < 256 && Serial.available(); ++i) {
    int b = Serial.read();
    if (b < 0)
      break;
    bridge.receive(uint8_t(b), millis());
  }
  delay(1);
}
