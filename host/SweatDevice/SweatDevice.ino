// One generic runtime. The immutable data partition supplies the actual program.
#include <Arduino.h>
#include <esp_partition.h>
#include <esp_timer.h>
#include "esp_hardware.h"
#include "runner.h"

static sweat::Runner runtime;
static EspHardware device;
static esp_partition_mmap_handle_t mapping;
static bool periodic = false;

static void waitUs(uint32_t us) {
  const int64_t end = esp_timer_get_time() + us;
  if (us >= 2000)
    delay(us / 1000 - 1);
  const int64_t left = end - esp_timer_get_time();
  if (left > 0)
    delayMicroseconds(uint32_t(left));
}

static void stopDevice() {
  periodic = false;
  device.end(runtime.config);
  esp_partition_munmap(mapping);
}

void setup() {
  const esp_partition_t *partition = esp_partition_find_first(
      ESP_PARTITION_TYPE_DATA, static_cast<esp_partition_subtype_t>(0x40), "sweat");
  if (!partition || partition->address != sweat::Runner::Address ||
      partition->size != sweat::Runner::Capacity)
    return;
  const void *data = nullptr;
  if (esp_partition_mmap(partition, 0, partition->size, ESP_PARTITION_MMAP_DATA,
                         &data, &mapping) != ESP_OK)
    return;
  if (!runtime.validate(static_cast<const uint8_t *>(data), partition->size, device.chip())) {
    esp_partition_munmap(mapping);
    return;
  }
  if (!device.begin(runtime.config) || !runtime.run(device, waitUs)) {
    stopDevice();
    return;
  }
  periodic = runtime.period != 0;
  // A successful one-shot keeps the final output levels until the next reset.
  if (!periodic)
    esp_partition_munmap(mapping);
}

void loop() {
  if (!periodic) {
    delay(1000);
    return;
  }
  delay(runtime.period);
  if (!runtime.run(device, waitUs))
    stopDevice();
}
