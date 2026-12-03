"""
End-to-End Automated Verification Suite for the sEMG PCB Design (Rev 2.0).

Verifies:
  1. KiCad S-expression syntax & balance for schematic, PCB, symbols & official footprints.
  2. Native KiCad 10 ERC (0 violations) and DRC (0 errors, 0 unconnected items).
  3. Analog + 1 kHz DSP simulation results (bandpass, stability, ESP32-C3 ADC range,
     >= 40 dB Nyquist attenuation at 50 Hz, < 10 mVpp resting noise).
  4. Unified JLCPCB BOM & CPL consistency (all LCSC PNs populated, zero missing placements).
  5. Gerber & Excellon Drill ZIP archive integrity.
  6. Production firmware parity (esp32_firmware/esp32_firmware.ino pins & divider scaling).
"""

from __future__ import annotations

import csv
import json
import zipfile
from pathlib import Path

PCB_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PCB_ROOT.parent.parent


def check_balanced_parens(text: str, label: str) -> None:
    depth = 0
    in_str = False
    escape = False
    for ch in text:
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if not in_str:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                assert depth >= 0, f"Unbalanced closing parenthesis in {label}"
    assert depth == 0, f"Unclosed parenthesis in {label}: depth={depth}"


def main() -> None:
    # 1. KiCad project files & official footprints
    sch_path = PCB_ROOT / "kicad" / "sEMG_ESP32C3_AD8232.kicad_sch"
    pcb_path = PCB_ROOT / "kicad" / "sEMG_ESP32C3_AD8232.kicad_pcb"
    sym_path = PCB_ROOT / "kicad" / "libs" / "sEMG_Parts.kicad_sym"
    pro_path = PCB_ROOT / "kicad" / "sEMG_ESP32C3_AD8232.kicad_pro"
    pretty_dir = PCB_ROOT / "kicad" / "libs" / "sEMG_Footprints.pretty"

    for p in (sch_path, pcb_path, sym_path, pro_path):
        assert p.exists() and p.stat().st_size > 100, f"Missing or empty KiCad file: {p}"
    check_balanced_parens(sch_path.read_text(encoding="utf-8"), sch_path.name)
    check_balanced_parens(pcb_path.read_text(encoding="utf-8"), pcb_path.name)
    check_balanced_parens(sym_path.read_text(encoding="utf-8"), sym_path.name)
    mod_files = list(pretty_dir.glob("*.kicad_mod"))
    assert len(mod_files) == 16, f"Expected 16 official footprints, found {len(mod_files)}"
    for mf in mod_files:
        check_balanced_parens(mf.read_text(encoding="utf-8"), mf.name)

    # 2. Native KiCad ERC & DRC
    erc = json.loads((PCB_ROOT / "production" / "kicad_native_erc.json").read_text(encoding="utf-8"))
    erc_v = sum(len(s.get("violations", [])) for s in erc.get("sheets", []))
    assert erc_v == 0, f"Expected 0 ERC violations, got {erc_v}"

    drc = json.loads((PCB_ROOT / "production" / "kicad_native_drc.json").read_text(encoding="utf-8"))
    drc_errors = [v for v in drc.get("violations", []) if v.get("severity") == "error"]
    unconnected = drc.get("unconnected_items", [])
    assert len(drc_errors) == 0, f"Expected 0 DRC errors, got {len(drc_errors)}: {drc_errors[:3]}"
    assert len(unconnected) == 0, f"Expected 0 unconnected items, got {len(unconnected)}"

    # 3. Simulation Results
    sim = json.loads((PCB_ROOT / "simulations" / "simulation_results.json").read_text(encoding="utf-8"))
    bp = sim["ad8232_analog_bandpass"]
    dsp = sim["mcu_1khz_dsp"]
    tr = sim["transient_and_noise_tests"]
    assert 950.0 <= bp["midband_gain_v_per_v"] <= 1050.0, f"Unexpected AD8232 gain: {bp}"
    assert 18.0 <= bp["f_low_3db_hz"] <= 24.0, f"Unexpected HPF cutoff: {bp}"
    assert 420.0 <= bp["f_high_3db_adc_hz"] <= 480.0, f"Unexpected LPF cutoff: {bp}"
    assert bp["adc_max_voltage_v"] < 2.5, f"ADC max exceeds ESP32-C3 linear limit: {bp}"
    assert bp["sallen_key_worst_case_stability_margin"] > 0.4, f"Low Sallen-Key stability margin: {bp}"
    assert dsp["attenuation_at_50hz_nyquist_db"] <= -40.0, f"Anti-aliasing at 50 Hz insufficient: {dsp}"
    assert tr["resting_noise_pp_mv"] < 10.0, f"Resting noise exceeds 10 mVpp: {tr}"
    assert tr["adc_within_esp32c3_linear_limit"] is True

    # 4. JLCPCB BOM & CPL consistency
    bom_path = PCB_ROOT / "production" / "JLCPCB_BOM.csv"
    cpl_path = PCB_ROOT / "production" / "JLCPCB_CPL.csv"
    smt_refs = set()
    with bom_path.open(encoding="utf-8") as f:
        bom_rows = list(csv.DictReader(f))
        assert len(bom_rows) >= 30, f"Unexpected BOM row count: {len(bom_rows)}"
        for r in bom_rows:
            assert r["JLCPCB Part #"].startswith("C"), f"Missing LCSC PN in BOM row: {r}"
            assert r["MPN"] and r["Manufacturer"], f"Incomplete BOM row: {r}"
            if r["JLCPCB Tier"] != "THT":
                for ref in r["Designator"].split(","):
                    smt_refs.add(ref.strip())

    with cpl_path.open(encoding="utf-8") as f:
        cpl_rows = list(csv.DictReader(f))
        cpl_refs = {r["Designator"].strip() for r in cpl_rows}
        assert cpl_refs == smt_refs, f"CPL/BOM SMT mismatch: missing={smt_refs - cpl_refs}, extra={cpl_refs - smt_refs}"

    # 5. Gerber ZIP completeness
    zip_path = PCB_ROOT / "production" / "sEMG_ESP32C3_AD8232_Gerbers.zip"
    assert zip_path.exists()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        required = {
            "sEMG_ESP32C3_AD8232-F_Cu.gtl",
            "sEMG_ESP32C3_AD8232-B_Cu.gbl",
            "sEMG_ESP32C3_AD8232-F_Mask.gts",
            "sEMG_ESP32C3_AD8232-B_Mask.gbs",
            "sEMG_ESP32C3_AD8232-F_Paste.gtp",
            "sEMG_ESP32C3_AD8232-B_Paste.gbp",
            "sEMG_ESP32C3_AD8232-F_Silkscreen.gto",
            "sEMG_ESP32C3_AD8232-B_Silkscreen.gbo",
            "sEMG_ESP32C3_AD8232-Edge_Cuts.gm1",
            "sEMG_ESP32C3_AD8232-PTH.drl",
            "sEMG_ESP32C3_AD8232-NPTH.drl",
            "sEMG_ESP32C3_AD8232-job.gbrjob",
        }
        assert required.issubset(names), f"Missing Gerber files in ZIP: {required - names}"

    # 6. Production Firmware Parity (single source of truth in repo root esp32_firmware/)
    fw_path = REPO_ROOT / "esp32_firmware" / "esp32_firmware.ino"
    fw = fw_path.read_text(encoding="utf-8")
    for expected_snippet in (
        "#define EMG_SIMULATED 0",
        "constexpr int EMG_PIN       = 4;",
        "constexpr int VBAT_PIN      = 3;",
        "constexpr int LO_PLUS_PIN   = 5;",
        "constexpr int LO_MINUS_PIN  = 6;",
        "constexpr int SDN_PIN       = 7;",
        "constexpr int LED_PIN       = 10;",
        "constexpr double ADC_DIVIDER_INV = 32.0 / 22.0;",
        "esp_timer_start_periodic",
    ):
        assert expected_snippet in fw, f"Firmware missing expected Rev 2.0 definition: {expected_snippet}"

    print("ALL PCB REV 2.0 VERIFICATION CHECKS PASSED (0 ERC, 0 DRC ERRORS, 0 UNCONNECTED)!")


if __name__ == "__main__":
    main()
