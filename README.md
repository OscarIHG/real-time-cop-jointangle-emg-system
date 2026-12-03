# Real-Time CoP-JointAngle-EMG System

[![CI](https://github.com/OscarIHG/real-time-cop-jointangle-emg-system/actions/workflows/ci.yml/badge.svg)](https://github.com/OscarIHG/real-time-cop-jointangle-emg-system/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![DOI](https://img.shields.io/badge/DOI-10.1007%2F978--3--032--13729--6__38-blue)](https://doi.org/10.1007/978-3-032-13729-6_38)

Integrated open-source system for real-time synchronous acquisition of **Center of Pressure (CoP)**, **Pelvic Obliquity (Joint Angle)**, and **Abdominal sEMG**.

Based on the paper: *"Design of a System for the Real-Time Acquisition of Center of Pressure, Joint Angle, and Abdominal EMG"* — published in **IFMBE Proceedings, vol. 137**, Springer, 2026. [→ Read the paper](https://link.springer.com/chapter/10.1007/978-3-032-13729-6_38)

---

## Hardware Documentation

For complete hardware assembly guides and Bill of Materials (BOM), visit the project's [GitHub Wiki](https://github.com/OscarIHG/real-time-cop-jointangle-emg-system/wiki).

The complete, JLCPCB-ready **sEMG PCB Rev 2.0** (`ESP32-C3-WROOM-02-N4` + `AD8232ACPZ-R7`, KiCad 10 native files, official IPC-7351 footprints, Gerbers, BOM/CPL, SPICE simulations, and test plan) is integrated in [`hardware/emg_pcb/`](hardware/emg_pcb/README.md). *(Note: the paper's "AD8832" is a typo for Analog Devices' **AD8232**.)*

---

## Features

Designed for **Raspberry Pi 4 (Raspberry Pi OS 64-bit)** and **Windows 10/11** (Python 3.11):

* **Central Coordinator:** `acquisition_systems/session.py` synchronizes all three streams, routes every sample to the recorder, tracks live rates, and exports the dataset. Runs behind either GUI or headless over SSH.
* **Data Visualization:** Two interchangeable GUIs matching the paper's 2×2 layout (Abdominal EMG, Center of Pressure, Body-Tracking, Joint Angle): **PyQtGraph** (`gui_backend: qt`, default, fastest) and **Tkinter + Matplotlib** with blitting (`gui_backend: tk`, matching paper Fig. 3).
* **Wireless sEMG (PCB Rev 2.0 + BLE 5.0):** `esp32_firmware/esp32_firmware.ino` samples the AD8232 front-end (`21.6–467 Hz`, `G = 1013`) at **1000 Hz** via `esp_timer`, runs pre-rectification 60 Hz notch + precision full-wave rectification + 4th-order 10 Hz Butterworth LPF (`-56.2 dB` at 50 Hz Nyquist), decimates to **100 Hz**, and streams over **BLE 5.0 Nordic UART Service (`bleak`)** with no OS pairing or COM port required. Supports AD8232 **leads-off detection (`NaN`)** with live `[LEADS-OFF]` GUI alerts.
* **Built-in Simulator Fallback:** With `emg_source: auto`, if the sEMG PCB is off, the receiver falls back to a deterministic synthetic 100 Hz sEMG (bit-exact mirror of the firmware's `EMG_SIMULATED 1` model).
* **Force Plate (CoP):** PhidgetBridge `1046_1` at **125 Hz** (`8 ms`, paper requires ≥ 80 Hz), CoP from paper Eqs. (1)–(2) using load-cell center distances (`48.38 × 33.04 cm`), per-channel FIFO frame assembly, event-driven auto-tare, `NaN` when unloaded (`< 5 kg`), and `[OVERLOAD]` warnings.
* **Photogrammetry / Pose:** MediaPipe Pose (33 landmarks, `model_complexity: 0`) running on the newest frame from a dedicated capture thread (~7–10 fps on RPi 4 vs ~2 fps in the paper). Recommended camera: **HBVCAM-W202012HD (USB UVC)**; the paper's CSI camera (`Rpi P5V04A V1.3`) remains supported via `rpicam-vid`.
* **Data Recording & Post-Processing:** Lossless native-rate CSVs (`_emg.csv`, `_cop.csv`, `_pose.csv`), merged CSV on the EMG timeline, metadata JSON, and automatic post-acquisition processing (alias-aware FFT notch → 6th-order 10 Hz Butterworth → Hilbert envelope) using pure NumPy/SciPy (no `pandas` dependency).

---

## Installation

One command per platform creates an isolated Python 3.11 environment in `venv/` without modifying the system Python. Every external download is pinned and verified (GPG fingerprint for Phidgets apt; SHA-256 for Micromamba, `uv`, and the Windows Phidget22 installer).

### 1. Clone the repository
```bash
git clone https://github.com/OscarIHG/real-time-cop-jointangle-emg-system.git
cd real-time-cop-jointangle-emg-system
```

### 2. Run the setup script

**Raspberry Pi OS / Debian (64-bit)**
```bash
./setup.sh
```
Installs system packages (`bluez`, `v4l-utils`, OpenCV runtime, `rpicam-apps`), the signed `libphidget22` driver, USB/Bluetooth permissions (`plugdev`, `video`, `bluetooth`), creates `venv/` via Micromamba (`pyqt=5`, `pyqtgraph`, `tk`) + `requirements.txt`, and runs `doctor`. Log out and back in if groups were added.

**Windows 10/11**
```powershell
.\setup.ps1
```
*(If PowerShell blocks script execution, run `powershell -ExecutionPolicy Bypass -File .\setup.ps1` once.)* Downloads pinned `uv`, launches the Phidget22 driver installer, creates `venv\` with Python 3.11 + `requirements.txt`, and runs `doctor`.

**Installer Options**

| Linux | Windows | Effect |
|-------|---------|--------|
| `./setup.sh --clean` | `.\setup.ps1 -Clean` | Rebuild `venv` from scratch |
| `./setup.sh --yes` | — | Unattended run |
| — | `.\setup.ps1 -SkipDriver` | Skip Phidget22 driver installer |

### 3. Verify installation and hardware
```bash
./venv/bin/python -m acquisition_systems.doctor           # Linux / Raspberry Pi
.\venv\Scripts\python.exe -m acquisition_systems.doctor   # Windows
```
Checks Python 3.11, libraries (`bleak`, `mediapipe`, `Phidget22`, etc.), `config.yaml`, PhidgetBridge, camera, BLE scan for `ESP32Roquiva`, display, and device groups. Use `--quick` to skip opening hardware.

> **BLE 5.0 Connection (No Manual Pairing):** Simply turn on the sEMG PCB (`SW1 = ON`). `bleak` discovers and connects to `ESP32Roquiva` directly over BLE on Windows, Raspberry Pi, and macOS — no OS Bluetooth pairing dialog or COM port is needed.

---

## Usage

**Linux / Raspberry Pi:**
```bash
./venv/bin/python -m acquisition_systems.app_gui            # PyQtGraph (default)
./venv/bin/python -m acquisition_systems.app_gui --gui tk   # Tkinter + Matplotlib (paper Fig. 3)
```

**Windows:**
```powershell
.\venv\Scripts\python.exe -m acquisition_systems.app_gui
```

**Headless / SSH:**
```bash
./venv/bin/python -m acquisition_systems.session --duration 20 [--emg-source ble|simulated|auto]
```

### Data Acquisition Workflow
1. Launch the application with the **force plate unloaded** until auto-tare finishes and live rates appear in the status bar.
2. Enter recording length (s) and optional **Filename**.
3. Press **Start** (**Stop** ends early); **Tare** is available whenever idle.
4. Press **Save** to write to `sessions/<date>/`:
   * `<name>.csv` (merged on EMG timeline)
   * `<name>_emg.csv`, `<name>_cop.csv`, `<name>_pose.csv` (native rates)
   * `<name>_meta.json` (config, rates, tare, drops, leads-off & overload counts)
   * `<name>_emg_processed.csv` / `.png` (Butterworth 6th order 10 Hz + Hilbert envelope)

### Post-Processing & Benchmarks
```bash
./venv/bin/python scripts/post_process_emg.py [path/to/<name>_emg.csv] [--no-show] [--png out.png]
./venv/bin/python scripts/hw_benchmark.py cop      # PhidgetBridge rate, jitter, tare
./venv/bin/python scripts/hw_benchmark.py camera --snapshot frame.jpg
./venv/bin/python scripts/hw_benchmark.py pose [--file person.jpg]
./venv/bin/python scripts/hw_benchmark.py emg --source ble
./venv/bin/python scripts/hw_benchmark.py dsp      # notch cost per tick
./venv/bin/python scripts/hw_benchmark.py render   # matplotlib vs PyQtGraph
```

### Tests & PCB Verification
```bash
./venv/bin/python -m unittest discover -s tests -v
./venv/bin/python hardware/emg_pcb/scripts/verify_pcb.py
```

---

## Camera

| Camera | Status | Connection | Notes |
|--------|--------|------------|-------|
| **HBVCAM-W202012HD (USB UVC)** | **Recommended**, validated on Raspberry Pi 4 & Windows | USB | Default fallback under `cam_backend: auto` (or force via `opencv`) |
| Rpi P5V04A V1.3 (CSI, OV5647) | Used in the paper; supported, **not validated** | CSI ribbon | Raspberry Pi only, via `rpicam-vid` |

---

## Configuration (`config.yaml`)

| Key | Purpose |
|-----|---------|
| `gui_backend` | `qt` (PyQtGraph) or `tk` (Tkinter + Matplotlib) |
| `emg_source` | `auto` (BLE, falling back to built-in simulator), `ble` or `simulated` |
| `emg_ble_name` / `emg_ble_address` | BLE advertised name (`ESP32Roquiva`) and optional MAC/UUID filter |
| `emg_sample_rate_hz` | Must match `SAMPLE_RATE_HZ` in `esp32_firmware.ino` (`100`) |
| `emg_notch_method` | `fft` (paper: alias-aware FFT → remove → IFFT) or `iir` (streaming) |
| `cop_gain` | Manufacturer factor in kg per V/V (`200000` for 200 kg / 1.0 mV/V), scalar or list of four |
| `cop_x_dist_cm` / `cop_y_dist_cm` | Distances between load-cell **centres** (`48.38` / `33.04` cm) |
| `cop_interval_ms` | PhidgetBridge data interval (`8` ms = 125 Hz) |
| `cam_backend` / `cam_rotation` | `auto`, `opencv` (USB), `rpicam` (CSI) or `file`; physical mounting rotation |

---

## Repository Structure

```text
real-time-cop-jointangle-emg-system/
├── .github/workflows/ci.yml        # Automated unit tests, PCB & installer checks
├── CITATION.cff                    # Academic citation metadata
├── LICENSE                         # MIT License
├── README.md                       # Overview, installation and usage guide
├── config.yaml                     # Hardware & DSP configuration
├── requirements.txt                # Pinned Python dependencies (bleak, mediapipe, Phidget22, ...)
├── setup.sh / setup.ps1            # One-command installers (Raspberry Pi / Windows)
├── esp32_firmware/
│   ├── README.md                   # ESP32-C3 flashing & protocol guide
│   └── esp32_firmware.ino          # Production firmware (1 kHz DSP + BLE 5.0 NUS)
├── hardware/
│   ├── 3d_prints/camera_enclosure/ # 3D printable STL mount for HBVCAM-W202012HD
│   ├── 3d_prints/emg_enclosure/    # 3D printable STL enclosure for sEMG PCB Rev 2.0
│   └── emg_pcb/                    # Complete sEMG PCB Rev 2.0 (KiCad 10, Gerbers, BOM/CPL, SPICE)
├── scripts/
│   ├── post_process_emg.py         # Offline Butterworth + Hilbert CLI
│   └── hw_benchmark.py             # Console rate/fps/jitter/render benchmarks
├── tests/
│   └── test_*.py                   # Unit tests (DSP, CoP, BLE/EMG/NaN, recorder, config)
└── acquisition_systems/
    ├── app_gui.py / app_qt.py / app_tk.py  # PyQtGraph & Tkinter GUIs
    ├── session.py                  # Central coordinator + headless runner
    ├── doctor.py                   # Installation & hardware diagnostic (BLE, CoP, camera)
    ├── postprocess.py              # Butterworth + Hilbert pipeline (pure NumPy/SciPy)
    ├── recorder.py                 # Bounded buffers and lossless/merged CSV export
    ├── common/                     # config.py, dsp.py, types.py, utils.py
    └── workers/                    # emg.py (BLE + sim), emg_sim.py, cop.py, camera.py, pose.py
```

---

## Troubleshooting

Run `python -m acquisition_systems.doctor` first — every warning or error prints an actionable fix.

* **sEMG PCB not found over BLE:** Ensure `SW1` is **ON** and the white status LED (`GPIO10`) is blinking (advertising as `ESP32Roquiva`). Do **not** pair it as a Bluetooth Classic COM port; `bleak` connects directly over BLE. On Linux, verify `systemctl status bluetooth` is active and your user is in the `bluetooth` group.
* **`[LEADS-OFF]` shown in status bar:** One or more surface electrodes detached (`LOD+`/`LOD−` high). Re-seat the Ag/AgCl pads; timestamps remain synchronized and gaps are cleanly recorded as `NaN`.
* **Force Plate Access Denied (Linux):** Log out and back in after `setup.sh` so `plugdev` takes effect, then unplug and replug the PhidgetBridge USB cable.
* **Force Plate on Windows:** Ensure the Phidget22 driver is installed and close the Phidget Control Panel (only one app can claim the bridge at a time).
* **Low USB camera frame rate in dim light:** Add lighting or set `cam_constant_fps: true` in `config.yaml`.
