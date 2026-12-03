# ESP32-C3 sEMG Firmware

Single production firmware for the **sEMG PCB Rev 2.0 (`ESP32-C3-WROOM-02-N4` + `AD8232`)** located in [`hardware/emg_pcb/`](../hardware/emg_pcb/).

> **Safety Warning:** Never attach surface electrodes to a person while the USB-C cable is plugged in. Always run on the internal 1S LiPo battery during physiological measurements.

---

## Architecture (`esp32_firmware.ino`)

- **Sampling:** 1000 Hz periodic hardware timer (`esp_timer`, compatible with both ESP32 Arduino Core 2.x and 3.x).
- **ADC Scaling:** Reads `GPIO4` (`ADC1_CH4`) with `analogReadMilliVolts()` and compensates the `10 kΩ / 22 kΩ` divider (`× 32/22`) so the full `0–3.3 V` AD8232 output fits inside the ESP32-C3's linear `0–2.5 V` ADC window.
- **On-MCU Real-Time DSP (1000 Hz):**
  1. DC baseline tracking (`fc = 0.5 Hz` around `VREF ≈ 1.65 V`).
  2. Pre-rectification digital IIR notch (`MAINS_NOTCH_HZ = 60` or `50`, `Q = 15`) to eliminate power-line hum *before* rectification.
  3. Zero-deadzone full-wave rectification (`1.8 × |v_ac|`).
  4. 4th-order Butterworth low-pass filter (`fc = 10 Hz`, `-56.2 dB` at 50 Hz Nyquist, `-62.7 dB` at 60 Hz).
  5. `10:1` decimation → **100 Hz** unipolar envelope (`0.0–3.3 V`), matching `emg_sample_rate_hz: 100` in `config.yaml`.
- **Wireless Transport:** **BLE 5.0 Nordic UART Service (NUS)** advertised as `ESP32Roquiva`. Sends 4 samples per notification (`25 notifications/s`, `"0.1234\r\n"` per line). Works natively on Windows, Raspberry Pi (Linux), and macOS via `bleak` with **no manual OS pairing or COM port setup**.
- **Leads-Off & Power Management:** Reads AD8232 `LOD+` (`GPIO5`) and `LOD−` (`GPIO6`) and transmits `"NaN\r\n"` when an electrode detaches. Puts the AD8232 into shutdown (`SDN` on `GPIO7`) while idle.
- **Commands:**
  - `'1'` — Start acquisition (over BLE or native USB Serial for bench tests)
  - `'2'` — Stop acquisition (also stops automatically on BLE disconnect)
  - `'B'` — Query battery voltage (`VBAT:x.xxx\r\n` from `GPIO3`)

## Simulation Mode

| `#define EMG_SIMULATED` | Behavior |
|---|---|
| `0` (default) | Reads the physical AD8232 front-end on `GPIO4` |
| `1` | Streams the deterministic synthetic sEMG model (bit-exact mirror of `acquisition_systems/workers/emg_sim.py`: 0.30 V baseline + tonic activity + 5 s periodic bursts + deliberate 60 Hz tone) |

## Pin Map (PCB Rev 2.0)

| GPIO | Pin | Function |
|---|---|---|
| `GPIO4` | Pin 3 | AD8232 scaled output (`ADC1_CH4`) |
| `GPIO3` | Pin 15 | Battery voltage divider `VBAT/2` (`ADC1_CH3`) |
| `GPIO5` | Pin 4 | AD8232 `LOD+` |
| `GPIO6` | Pin 5 | AD8232 `LOD−` |
| `GPIO7` | Pin 6 | AD8232 `SDN` (active HIGH) |
| `GPIO10` | Pin 10 | Status LED (blinking = idle, solid = acquiring) |
| `GPIO18` / `GPIO19` | Pins 13 / 14 | Native USB Serial/JTAG (`D−` / `D+`) |

## Flashing via Native USB-C

1. Disconnect all electrodes from `J1` and flip `SW1` to **ON** (USB-C powers the board directly via the load-sharing power-path, even without a battery connected).
2. Connect the PCB via USB-C (enumerates natively as `/dev/ttyACM0` on Linux/Raspberry Pi or `COMx` on Windows).
3. If the board does not auto-enter bootloader, hold `SW3 (BOOT)` while tapping `SW2 (EN/RESET)`.
4. Compile and flash:

```bash
arduino-cli core install esp32:esp32
arduino-cli compile --fqbn esp32:esp32:esp32c3:CDCOnBoot=cdc esp32_firmware
arduino-cli upload  --fqbn esp32:esp32:esp32c3:CDCOnBoot=cdc -p /dev/ttyACM0 esp32_firmware
```

In the Arduino IDE, select **Board:** `ESP32C3 Dev Module` and enable **USB CDC On Boot: Enabled**.
