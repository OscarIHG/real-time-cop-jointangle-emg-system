# 3D-Printable Enclosure — sEMG PCB Rev 2.0

Custom two-piece protective enclosure (`84.0 × 54.0 × 21.4 mm`) tailored to the exact coordinates of the **sEMG PCB Rev 2.0 (`78 × 48 mm`)** in [`hardware/emg_pcb/`](../../emg_pcb/README.md).

![3D Enclosure Preview](enclosure_preview.png)

## Files

| File | Description |
|---|---|
| `emg-enclosure-bottom.stl` | Lower shell with 1S LiPo battery bay (`8.5 mm` height), 4× M3 PCB standoffs, exact edge cutouts for `J1` (3.5 mm TRS jack), `J2` (USB-C), and `SW1` (power switch), plus two waist-belt/strap ears |
| `emg-enclosure-top.stl` | Snap-lip lid (pre-oriented upside-down for support-free printing) with 4× M3 screw bosses and aligned access holes for `D3` (charge LED), `D4` (status LED), `SW2` (RESET), and `SW3` (BOOT) |
| `emg_enclosure.scad` | Parametric OpenSCAD source (adjust `bat_h` if using a thicker LiPo cell) |
| `generate_enclosure.py` | Pure-Python STL & preview generator synchronized with `hardware/emg_pcb/scripts/build_pcb.py` |

## Recommended Print Settings

- **Material:** PLA or PETG (matte dark or light color; **do not** use carbon-fiber/conductive filament near the ESP32-C3 BLE antenna on the right side).
- **Layer height:** `0.20 mm`
- **Infill:** `20 %` gyroid or grid
- **Perimeters / Walls:** `3`
- **Supports:** **None required** (both parts are already oriented flat on the build plate).

## Hardware & Assembly

1. Place a **1S 3.7 V LiPo battery** (up to `58 × 26 × 8 mm`, e.g., `603450` or `503562`, ≥ 1000 mAh with PCM) between the retention ribs in `emg-enclosure-bottom.stl` with a thin strip of double-sided foam tape.
2. Connect the JST-PH plug to `J3` on the PCB (double-check `+`/`-` silkscreen polarity!).
3. Seat the **sEMG PCB Rev 2.0** on the 4 corner standoffs so `J1` (3.5 mm jack), `SW1` (slide switch), and `J2` (USB-C) align with their wall openings.
4. Place `emg-enclosure-top.stl` on top and fasten from underneath with **4× M3 × 16 mm** screws (they pass through the bottom floor and isolated PCB M3 holes and self-tap into the lid's `2.7 mm` bosses).
5. Thread a `25 mm` elastic waist band through the two rear strap ears to secure the module during postural trials without pulling on the electrode leads.
