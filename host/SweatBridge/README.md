# Sweat serial bridge

The bridge runs one reviewed I²C or SPI binding on an ESP32, ESP32-C3 or ESP32-S3. Sweat sends bytes and explicit GPIO actions over a dedicated serial port. The application owns the peripheral commands and delays. The bridge has no file, shell, network, flash-writing or arbitrary-memory command.

## What was checked

The Arduino sketch was built with Arduino CLI 1.6.0 and Espressif Arduino core 4.0.0. The Python host runs on macOS and Linux with the standard library. The test suite compiles the same sketch into a native harness and replaces its serial, GPIO, I²C and SPI peripherals with fakes. A private pseudo-terminal exercises the POSIX serial path. These checks cover message framing, the exact pin mask for each chip, transfer boundaries, repeated starts, SPI chip select, negative replies, duplicate requests and idle release. They provide no physical timing or electrical measurements.

From the kit checkout, these commands build and test without connecting to a board.

```sh
for chip in esp32 esp32c3 esp32s3
do
  arduino-cli compile --fqbn "esp32:esp32:$chip" --build-path "$PWD/build/esp-$chip" host/SweatBridge
done
python3 -m unittest discover -s tests -p test_esp_bus.py
```

These generic board profiles use UART0 by default. A board wired for native USB CDC may require different board options and a different port. Building does not install firmware.

## Using a bridge

`sweat bus FILE --esp32 PORT --line sda=21 --line scl=22` prepares a passive preview for an I²C stream with no auxiliary lines. Replace the placeholders and pin numbers with the actual board assignments. The preview checks the binding in memory. An explicit `--apply` with that exact preview receipt opens the port and enables the requested operations. The receipt protects against an intervening change. It cannot verify wiring.

`sweat bridge --identify PORT` explicitly opens the port and asks the bridge to identify itself. The firmware does not configure any bus or auxiliary GPIO for identification. The host requests 115200 baud, 8N1 with hardware flow control and hangup disabled. It sends no DTR/RTS commands. Some OS drivers and USB adapters still pulse reset when a port opens. Use a known bridge on its own serial port. See [Espressif’s reset-circuit notes](https://docs.espressif.com/projects/esptool/en/latest/esp32/advanced-topics/boot-mode-selection.html).

Use GPIO numbers from the board schematic. All pins must be distinct. The list excludes boot straps, usual flash and PSRAM pins, serial console pins and native USB where applicable. A board can reserve additional pins for its own circuitry. Confirm the attached peripheral’s logic levels, power, pull-ups, idle states and bus timing. Keep external debug hardware disconnected from any signals it shares.

| Chip | Permitted GPIO numbers | Pin reference |
| --- | --- | --- |
| ESP32 | 4, 13, 14, 18, 19, 21–23, 25–27, 32, 33 | [ESP32 GPIO](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/peripherals/gpio.html) |
| ESP32-C3 | 0, 1, 3–7, 10 | [ESP32-C3 GPIO](https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/api-reference/peripherals/gpio.html) |
| ESP32-S3 | 1, 2, 4–18, 21, 47 | [ESP32-S3 GPIO](https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/api-reference/peripherals/gpio.html) |

- **I²C** requires `sda` and `scl`, address 0x08–0x77, mode 0 and 10–400 kHz. A transfer has 1–127 bytes total across both directions. A combined transaction writes a prefix, issues a repeated start and reads the requested bytes. Pure reads and writes work too. The peripheral timeout is 300 ms. See [Wire on ESP32](https://docs.espressif.com/projects/arduino-esp32/en/latest/libraries/i2c.html).
- **SPI** requires `sck`, `mosi` and `cs`. Add `miso` for reads. Use address 0, mode 0–3 and a requested clock from 100 kHz to 20 MHz. The core rounds to the available clock divider. A transfer has 1–4096 total bytes, MSB first. Software CS stays low for the prefix and all read clocks. Only the read suffix is returned. Dummy bytes are zero. Choose a suitable external CS pull-up when needed. See [SPI on ESP32](https://docs.espressif.com/projects/arduino-esp32/en/latest/libraries/spi.html).
- **Auxiliary lines** allow up to eight named outputs. The first explicit write drives the requested physical level. Closing or expiring a configured session releases bus pins and used outputs to floating inputs. A released line has no guaranteed level.

The kit never retries a state-changing command. A timeout may happen after a peripheral has acted. Check the device state before any new attempt. The wire protocol detects accidental corruption and stale replies. It does not authenticate peers or isolate untrusted firmware. Serial bandwidth, USB scheduling and round trips limit throughput. A 20 MHz SPI clock does not imply a 20 Mbit/s host link.

## SWB1 wire format

All multibyte integers are little-endian. Delimit each frame with 0x7E. Inside a frame prefix 0x7D and 0x7E with 0x7D and XOR the escaped byte with 0x20. A decoded frame contains `SWB1`, opcode u8, sequence u32, session u32, payload length u16, payload and a u32 CRC-32 matching Python zlib over the preceding decoded bytes. The maximum payload is 4098 bytes. The receiver discards invalid lengths, malformed escapes and CRC failures. Replies set opcode bit 7 and prepend a status byte to their body.

| Request | Payload | Successful reply body |
| --- | --- | --- |
| 1 HELLO | 8-byte nonce with sequence and session zero | Same nonce, chip ID u8, I²C limit u8, SPI limit u16, auxiliary limit u8 and allowed GPIO mask u64. The header carries a fresh nonzero session. |
| 2 CONFIGURE | Packed configuration below | Empty |
| 3 SET_PIN | Auxiliary index u8 and level 0 or 1 u8 | Empty |
| 4 TRANSFER | Read count u16 and write bytes | Exactly the requested bytes |
| 5 RELEASE | Empty | Empty |

A configuration has kind u8 (1 for I²C, 2 for SPI), address u8, mode u8, Hz u32, four bus pins, auxiliary count u8 and that many GPIO numbers in ascending role-name order. I²C places SDA, SCL, 255, 255 in the four slots. SPI places SCK, MOSI, CS, MISO or 255. Chip IDs 1, 2, 3 mean ESP32, ESP32-C3 and ESP32-S3 respectively.

The host checks nonce, chip, capabilities and pin mask before configuring any peripheral. HELLO alone may retry during the 3.2-second boot window. Later requests use sequence 1 onward and a 2.5-second response deadline. Each valid sequence number is consumed once, including rejected commands. Configured sessions reject a second HELLO and expire after 60 seconds of inactivity. Status values 0–8 are success, busy, bad session, bad sequence, bad configuration, bad pin, bad transfer, peripheral error and unknown command.
