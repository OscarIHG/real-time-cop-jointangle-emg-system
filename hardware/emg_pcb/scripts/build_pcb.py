"""
Production KiCad 10 EDA Builder, 2-Layer A* Router & JLCPCB Fab Generator
for the sEMG Wireless Biopotential PCB (Rev 2.0: ESP32-C3-WROOM-02-N4 + AD8232ACPZ-R7)

Key features:
  - Uses 100% OFFICIAL KiCad 10 IPC-7351 footprints (copied locally into
    kicad/libs/sEMG_Footprints.pretty/ so the project is completely portable).
  - Exact AD8232 Rev. D Fig. 50 / Fig. 55 / Fig. 60 topology (21.6 - 467 Hz,
    G = 1013 = 60.1 dB, 0.00 dB peaking, DC leads-off + Fast Restore).
  - ESP32-C3 ADC linear-range divider (R23=10k / R29=22k / C13=10nF -> 0-2.27 V).
  - Load-sharing power-path (AO3401A + B5819W, JLCPCB Basic) + 600 mA LDO
    (AP2112K-3.3TRG1) with <1 uA slide-switch enable (MSK12C02).
  - Proper ESP32-C3 strapping (GPIO2 & GPIO8 pulled up via 10k, GPIO9 BOOT,
    status LED on non-strapping GPIO10, unused GPIOs left NC - never shorted).
  - Compact 78 x 48 mm 2-layer board (< 100x100 mm JLCPCB $2 tier).
  - Invokes native kicad-cli (10.x) for ERC, DRC, Gerber/Drill/POS export,
    2D SVGs and 3D raytraced PNG renders.
"""

from __future__ import annotations

import csv
import heapq
import json
import math
import os
import re
import shutil
import subprocess
import uuid
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

PCB_ROOT = Path(__file__).resolve().parent.parent
KICAD_DIR = PCB_ROOT / "kicad"
LIBS_DIR = KICAD_DIR / "libs"
PRETTY_DIR = LIBS_DIR / "sEMG_Footprints.pretty"
PROD_DIR = PCB_ROOT / "production"
GERBER_DIR = PROD_DIR / "gerbers"
IMG_DIR = PCB_ROOT / "docs" / "images"

for _d in (KICAD_DIR, LIBS_DIR, PRETTY_DIR, PROD_DIR, GERBER_DIR, IMG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

BOARD_W = 78.0
BOARD_H = 48.0
ORIGIN_X = 60.0
ORIGIN_Y = 50.0  # Board occupies X=[60..138], Y=[50..98] in KiCad Y-down coordinates

OFFICIAL_FOOTPRINTS = {
    "ESP32-C3-WROOM-02": "RF_Module.pretty/ESP32-C3-WROOM-02.kicad_mod",
    "QFN-20-1EP_4x4mm_P0.5mm_EP2.6x2.6mm": "Package_DFN_QFN.pretty/QFN-20-1EP_4x4mm_P0.5mm_EP2.6x2.6mm.kicad_mod",
    "USB_C_Receptacle_HRO_TYPE-C-31-M-12": "Connector_USB.pretty/USB_C_Receptacle_HRO_TYPE-C-31-M-12.kicad_mod",
    "Jack_3.5mm_CUI_SJ1-3523N_Horizontal": "Connector_Audio.pretty/Jack_3.5mm_CUI_SJ1-3523N_Horizontal.kicad_mod",
    "JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical": "Connector_JST.pretty/JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical.kicad_mod",
    "SW_Push_1P1T_XKB_TS-1187A": "Button_Switch_SMD.pretty/SW_Push_1P1T_XKB_TS-1187A.kicad_mod",
    "SW_SPDT_Shouhan_MSK12C02": "Button_Switch_SMD.pretty/SW_SPDT_Shouhan_MSK12C02.kicad_mod",
    "SOT-23": "Package_TO_SOT_SMD.pretty/SOT-23.kicad_mod",
    "SOT-23-5": "Package_TO_SOT_SMD.pretty/SOT-23-5.kicad_mod",
    "D_SOD-123": "Diode_SMD.pretty/D_SOD-123.kicad_mod",
    "R_0603_1608Metric": "Resistor_SMD.pretty/R_0603_1608Metric.kicad_mod",
    "C_0603_1608Metric": "Capacitor_SMD.pretty/C_0603_1608Metric.kicad_mod",
    "C_0805_2012Metric": "Capacitor_SMD.pretty/C_0805_2012Metric.kicad_mod",
    "LED_0603_1608Metric": "LED_SMD.pretty/LED_0603_1608Metric.kicad_mod",
    "MountingHole_3.2mm_M3": "MountingHole.pretty/MountingHole_3.2mm_M3.kicad_mod",
    "TestPoint_Pad_D1.5mm": "TestPoint.pretty/TestPoint_Pad_D1.5mm.kicad_mod",
}


def deterministic_uuid(key: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"real-time-cop-emg.pcb.rev2.{key}"))


def find_kicad_install() -> Tuple[Optional[Path], Optional[Path]]:
    """Locate kicad-cli and official KiCad footprint directory across OSes."""
    cli_path = shutil.which("kicad-cli")
    cli = Path(cli_path) if cli_path else None
    candidates_cli = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/KiCad/10.0/bin/kicad-cli.exe",
        Path(r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe"),
        Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"),
        Path("/usr/bin/kicad-cli"),
    ]
    if cli is None:
        for c in candidates_cli:
            if c.exists():
                cli = c
                break
    fp_dir = None
    if cli is not None:
        share_fp = cli.parent.parent / "share" / "kicad" / "footprints"
        if share_fp.exists():
            fp_dir = share_fp
    if fp_dir is None:
        for c in (
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/KiCad/10.0/share/kicad/footprints",
            Path("/usr/share/kicad/footprints"),
        ):
            if c.exists():
                fp_dir = c
                break
    return cli, fp_dir


# ------------------------------------------------------------------------------
# S-expression helpers for exact official KiCad footprint extraction
# ------------------------------------------------------------------------------
def extract_top_blocks(sexp: str, keyword: str) -> List[str]:
    """Return top-level child S-expressions starting with ``(keyword ``."""
    blocks = []
    depth = 0
    in_str = False
    esc = False
    start = None
    i = 0
    n = len(sexp)
    while i < n:
        ch = sexp[i]
        if esc:
            esc = False
            i += 1
            continue
        if ch == "\\":
            esc = True
            i += 1
            continue
        if ch == '"':
            in_str = not in_str
            i += 1
            continue
        if not in_str:
            if ch == "(":
                depth += 1
                if depth == 2 and sexp[i:i + len(keyword) + 2] == f"({keyword} ":
                    start = i
            elif ch == ")":
                if depth == 2 and start is not None:
                    blocks.append(sexp[start:i + 1])
                    start = None
                depth -= 1
        i += 1
    return blocks


@dataclass
class ExtractedPad:
    number: str
    ptype: str         # smd | thru_hole | np_thru_hole
    lx: float
    ly: float
    w: float
    h: float
    pad_rot: float
    drill: float
    has_copper: bool


def parse_footprint_pads(mod_text: str) -> List[ExtractedPad]:
    pads: List[ExtractedPad] = []
    for blk in extract_top_blocks(mod_text, "pad"):
        m_hdr = re.match(r'\(pad\s+"([^"]*)"\s+(\S+)\s+(\S+)', blk)
        if not m_hdr:
            continue
        pnum, ptype, _shape = m_hdr.group(1), m_hdr.group(2), m_hdr.group(3)
        m_at = re.search(r'\(at\s+([-0-9.]+)\s+([-0-9.]+)(?:\s+([-0-9.]+))?\)', blk)
        m_sz = re.search(r'\(size\s+([-0-9.]+)\s+([-0-9.]+)\)', blk)
        if not m_at or not m_sz:
            continue
        lx, ly = float(m_at.group(1)), float(m_at.group(2))
        prot = float(m_at.group(3)) if m_at.group(3) else 0.0
        w, h = float(m_sz.group(1)), float(m_sz.group(2))
        m_drl = re.search(r'\(drill(?:\s+oval)?\s+([-0-9.]+)(?:\s+([-0-9.]+))?\)', blk)
        drill = max(float(m_drl.group(1)), float(m_drl.group(2) or 0.0)) if m_drl else 0.0
        m_lyr = re.search(r'\(layers\s+([^)]+)\)', blk)
        lyr_str = m_lyr.group(1) if m_lyr else ""
        has_copper = ("Cu" in lyr_str) or (ptype == "np_thru_hole")
        pads.append(ExtractedPad(pnum, ptype, lx, ly, w, h, prot, drill, has_copper))
    return pads


def sync_official_footprints(fp_root: Optional[Path]) -> Dict[str, str]:
    """Copy official KiCad 10 footprints into local library and patch JLCPCB-friendly rules."""
    mods: Dict[str, str] = {}
    for fp_name, rel in OFFICIAL_FOOTPRINTS.items():
        dst = PRETTY_DIR / f"{fp_name}.kicad_mod"
        if fp_root is not None and (fp_root / rel).exists():
            txt = (fp_root / rel).read_text(encoding="utf-8")
            # Keep Reference text on F.Fab consistently in both .kicad_mod and .kicad_pcb
            txt = re.sub(
                r'(\(property\s+"Reference"[^)]+\(at[^)]+\)\s*\(layer\s+)"F\.SilkS"',
                r'\1"F.Fab"',
                txt,
                count=1,
            )
            # 1) SJ1-3523N: move optional Edge.Cuts cutout and overhanging F.SilkS outline to F.Fab/Dwgs.User
            #    so the rectangular board edge has zero clipped silkscreen or malformed-outline issues.
            if fp_name == "Jack_3.5mm_CUI_SJ1-3523N_Horizontal":
                txt = txt.replace('(layer "Edge.Cuts")', '(layer "Dwgs.User")')
                txt = txt.replace('(layer "F.SilkS")', '(layer "F.Fab")')
            # 2) ESP32-C3-WROOM-02: upgrade thermal via drills from 0.20 mm -> 0.30 mm
            #    (avoids JLCPCB micro-drill surcharge) and move module outline silkscreen to F.Fab
            #    so it never clips pads 1/9.
            if fp_name == "ESP32-C3-WROOM-02":
                txt = re.sub(r'\(size 0\.6 0\.6\)\s*\(drill 0\.2\)', '(size 0.55 0.55)\n\t\t(drill 0.3)', txt)
                txt = txt.replace('(layer "F.SilkS")', '(layer "F.Fab")')
                # Match 2-layer board stackup (keepout on F.Cu & B.Cu only -> 0 lib_footprint_mismatch)
                txt = re.sub(r'\(layers\s+"F\.Cu"\s+"B\.Cu"[^)]+\)', '(layers "F.Cu" "B.Cu")', txt)
            # 3) USB-C & MSK12C02 on bottom edge: move edge-adjacent silkscreen to F.Fab
            if fp_name in ("USB_C_Receptacle_HRO_TYPE-C-31-M-12", "SW_SPDT_Shouhan_MSK12C02"):
                txt = txt.replace('(layer "F.SilkS")', '(layer "F.Fab")')
            dst.write_text(txt, encoding="utf-8")
        elif not dst.exists():
            raise FileNotFoundError(f"Footprint {fp_name} missing locally and KiCad library not found.")
        mods[fp_name] = dst.read_text(encoding="utf-8")
    return mods


# ------------------------------------------------------------------------------
# Component & Netlist Database (Rev 2.0 — 100% Datasheet Verified)
# ------------------------------------------------------------------------------
@dataclass
class Component:
    ref: str
    value: str
    fp_name: str
    x: float           # Board X in mm [0..BOARD_W]
    y: float           # Board Y in mm [0..BOARD_H], KiCad Y-down (0=top, 48=bottom)
    rot: float         # KiCad CCW rotation in degrees
    pin_nets: Dict[str, str]
    lcsc: str
    mpn: str
    manufacturer: str
    jlc_tier: str      # Basic | Promotional | Extended | THT | DNP
    block: str
    description: str
    jlc_rot_offset: float = 0.0  # Offset added for JLCPCB CPL orientation if needed
    is_dnp: bool = False
    is_tht: bool = False


def build_components() -> List[Component]:
    """
    Board layout (78 x 48 mm, KiCad Y-down: Y=0 top, Y=48 bottom):
      - Left edge (X=0..34, Y=6..42): Analog Front-End (J1, D1, D2, R1-R13, C1-C6, C14, U1, R23/R29/C13)
      - Bottom-center (X=12..54, Y=26..48): Power & USB-C (J3, SW1, U6, J2, D5, Q1, U5, FB1, R30-R32)
      - Right side (X=52..78, Y=5..43): ESP32-C3-WROOM-02-N4 (U4 @ X=64.9, Y=24.0, rot=270 -> antenna X=68..78!)
        + SW2/SW3 buttons + D4/R38 status LED + R36/R37/R39/R40 pull-ups
      - Corners: H1..H4 M3 mounting holes
    """
    c: List[Component] = []

    def r0603(ref, val, x, y, rot, n1, n2, lcsc, mpn, blk, desc):
        c.append(Component(ref, val, "R_0603_1608Metric", x, y, rot, {"1": n1, "2": n2},
                           lcsc, mpn, "UNI-ROYAL", "Basic", blk, desc))

    def c0603(ref, val, x, y, rot, n1, n2, lcsc, mpn, mfr, blk, desc):
        c.append(Component(ref, val, "C_0603_1608Metric", x, y, rot, {"1": n1, "2": n2},
                           lcsc, mpn, mfr, "Basic", blk, desc))

    def c0805(ref, val, x, y, rot, n1, n2, lcsc, mpn, mfr, blk, desc):
        c.append(Component(ref, val, "C_0805_2012Metric", x, y, rot, {"1": n1, "2": n2},
                           lcsc, mpn, mfr, "Basic", blk, desc))

    # ==========================================================================
    # BLOCK 3.1: ELECTRODE INPUT, ESD PROTECTION & DC LEADS-OFF (AD8232 Fig. 50)
    # ==========================================================================
    # J1 on left edge (rot=270 puts opening facing left edge X=0)
    c.append(Component(
        "J1", "SJ1-3523N", "Jack_3.5mm_CUI_SJ1-3523N_Horizontal", 4.5, 22.0, 270.0,
        {"T": "RA", "R": "LA", "S": "RL"},
        "C20182914", "SJ1-3523N", "CUI Devices", "THT",
        "3.1 Entrada y Proteccion", "Jack TRS 3.5 mm montaje PCB (Tip=RA, Ring=LA, Sleeve=RL)",
        is_tht=True,
    ))
    # D1, D2: BAV99 dual series ESD clamp (Pin 1=GND, Pin 2=+3V3A, Pin 3=Signal)
    c.append(Component(
        "D1", "BAV99", "SOT-23", 14.5, 13.0, 0.0,
        {"1": "GND", "2": "+3V3A", "3": "RA"},
        "C2500", "BAV99,215", "Nexperia", "Basic",
        "3.1 Entrada y Proteccion", "Diodo ESD doble en serie para electrodo RA (Basic)",
    ))
    c.append(Component(
        "D2", "BAV99", "SOT-23", 14.5, 31.0, 0.0,
        {"1": "GND", "2": "+3V3A", "3": "LA"},
        "C2500", "BAV99,215", "Nexperia", "Basic",
        "3.1 Entrada y Proteccion", "Diodo ESD doble en serie para electrodo LA (Basic)",
    ))
    # R1, R2: 10k patient protection series resistors
    r0603("R1", "10k", 15.0, 18.0, 0.0, "RA", "INP", "C25804", "0603WAF1002T5E",
          "3.1 Entrada y Proteccion", "Resistencia de proteccion paciente IN+ (10 kOhm 1%)")
    r0603("R2", "10k", 15.0, 24.0, 0.0, "LA", "INN", "C25804", "0603WAF1002T5E",
          "3.1 Entrada y Proteccion", "Resistencia de proteccion paciente IN- (10 kOhm 1%)")
    # R3, R4: 10M DC leads-off pull-up resistors to +3V3A (AD8232 Datasheet Fig. 50!)
    r0603("R3", "10M", 19.5, 16.5, 0.0, "INP", "+3V3A", "C7250", "0603WAF1005T5E",
          "3.1 Entrada y Proteccion", "Polarizacion DC leads-off IN+ a +3V3A (10 MOhm, Fig. 50)")
    r0603("R4", "10M", 19.5, 27.5, 0.0, "INN", "+3V3A", "C7250", "0603WAF1005T5E",
          "3.1 Entrada y Proteccion", "Polarizacion DC leads-off IN- a +3V3A (10 MOhm, Fig. 50)")

    # ==========================================================================
    # BLOCK 3.2: AD8232ACPZ-R7 BIOPOTENTIAL FRONT-END (21.6 - 467 Hz, G = 1013)
    # ==========================================================================
    c.append(Component(
        "U1", "AD8232ACPZ-R7", "QFN-20-1EP_4x4mm_P0.5mm_EP2.6x2.6mm", 25.5, 22.0, 0.0,
        {
            "1": "HPDRIVE",
            "2": "INP",
            "3": "INN",
            "4": "RLDFB",
            "5": "RLD",
            "6": "HP_OUT",       # SW Fast-Restore switch (Fig. 55)
            "7": "OPAMP_P",
            "8": "VREF",         # REFOUT = 1.65 V
            "9": "OPAMP_N",
            "10": "AD8232_OUT",
            "11": "LO_N",        # -> ESP32-C3 GPIO6
            "12": "LO_P",        # -> ESP32-C3 GPIO5
            "13": "AD8232_SDN",  # -> ESP32-C3 GPIO7
            "14": "GND",         # AC/DC = GND -> DC leads-off mode
            "15": "+3V3A",       # FR = +3V3A -> Fast Restore enabled
            "16": "GND",
            "17": "+3V3A",
            "18": "REFIN",
            "19": "IAOUT",
            "20": "HPSENSE",     # Separate from HPDRIVE! (Fig. 55)
            "21": "GND",         # Exposed pad
        },
        "C43216", "AD8232ACPZ-R7", "Analog Devices", "Extended",
        "3.2 Front-End AD8232", "AFE biopotencial integrado (In-Amp G=100, Op-Amp, RLD, Leads-Off)",
    ))
    # HPF 2-pole (AD8232 Fig. 55): R5=10M (IAOUT-HPSENSE), C1=100nF (HPSENSE-HPDRIVE),
    #                              C2=100nF (IAOUT-HP_OUT), R6=120k (HP_OUT-VREF)
    r0603("R5", "10M", 22.5, 13.5, 0.0, "IAOUT", "HPSENSE", "C7250", "0603WAF1005T5E",
          "3.2 Front-End AD8232", "HPF Polo 1 realimentacion IA (10 MOhm -> fc1=15.9 Hz)")
    c0603("C1", "100nF", 22.5, 10.8, 0.0, "HPSENSE", "HPDRIVE", "C14663", "CC0603KRX7R9BB104", "YAGEO",
          "3.2 Front-End AD8232", "HPF Polo 1 integrador a HPDRIVE (100 nF)")
    c0603("C2", "100nF", 22.5, 31.0, 0.0, "IAOUT", "HP_OUT", "C14663", "CC0603KRX7R9BB104", "YAGEO",
          "3.2 Front-End AD8232", "HPF Polo 2 acoplamiento AC desde IAOUT (100 nF)")
    r0603("R6", "120k", 22.5, 33.8, 0.0, "HP_OUT", "VREF", "C25808", "0603WAF1203T5E",
          "3.2 Front-End AD8232", "HPF Polo 2 a VREF (120 kOhm -> fc2=13.3 Hz)")

    # Sallen-Key 2-pole LPF + Gain=10.01 (AD8232 Fig. 60):
    # R7=9.1k, R8=120k, C3=3.3nF, C4=1.0nF (OUT to LP_MID!), R9=9.1k, R10=82k
    r0603("R7", "9.1k", 27.5, 31.0, 0.0, "HP_OUT", "LP_MID", "C23260", "0603WAF9101T5E",
          "3.2 Front-End AD8232", "LPF Sallen-Key etapa 1 (9.1 kOhm 1%)")
    r0603("R8", "120k", 27.5, 33.8, 0.0, "LP_MID", "OPAMP_P", "C25808", "0603WAF1203T5E",
          "3.2 Front-End AD8232", "LPF Sallen-Key etapa 2 (120 kOhm 1%)")
    c0603("C3", "3.3nF", 32.0, 31.0, 0.0, "OPAMP_P", "VREF", "C1613", "CL10B332KB8NNNC", "Samsung",
          "3.2 Front-End AD8232", "LPF Sallen-Key capacitor a VREF (3.3 nF)")
    c0603("C4", "1nF", 32.0, 28.2, 0.0, "AD8232_OUT", "LP_MID", "C1588", "CL10B102KB8NNNC", "Samsung",
          "3.2 Front-End AD8232", "LPF Sallen-Key realimentacion OUT->LP_MID (1.0 nF)")
    r0603("R9", "9.1k", 32.0, 33.8, 0.0, "OPAMP_N", "VREF", "C23260", "0603WAF9101T5E",
          "3.2 Front-End AD8232", "Resistencia de ganancia a VREF (9.1 kOhm 1%)")
    r0603("R10", "82k", 36.5, 31.0, 0.0, "AD8232_OUT", "OPAMP_N", "C23254", "0603WAF8202T5E",
          "3.2 Front-End AD8232", "Realimentacion G=10.01 (82 kOhm 1%)")

    # VREF Divider (100k/100k + 100nF -> 1.65 V, 25 ms fast settling!)
    r0603("R11", "100k", 28.5, 13.5, 0.0, "+3V3A", "REFIN", "C25803", "0603WAF1003T5E",
          "3.2 Front-End AD8232", "Divisor REFIN superior (100 kOhm 1%)")
    r0603("R12", "100k", 28.5, 10.8, 0.0, "REFIN", "GND", "C25803", "0603WAF1003T5E",
          "3.2 Front-End AD8232", "Divisor REFIN inferior (100 kOhm 1% -> VREF=1.65V)")
    c0603("C5", "100nF", 28.5, 8.0, 0.0, "REFIN", "GND", "C14663", "CC0603KRX7R9BB104", "YAGEO",
          "3.2 Front-End AD8232", "Desacoplo REFIN (100 nF, t_settle=25 ms)")

    # RLD & SDN pull-up & AD8232 decoupling
    c0603("C6", "1nF", 18.5, 25.5, 0.0, "RLD", "RLDFB", "C1588", "CL10B102KB8NNNC", "Samsung",
          "3.2 Front-End AD8232", "Compensacion de fase integrador RLD (1.0 nF)")
    r0603("R13", "330k", 15.0, 27.0, 0.0, "RLD", "RL", "C23137", "0603WAF3303T5E",
          "3.2 Front-End AD8232", "Resistencia limitadora salida RLD a electrodo RL (330 kOhm)")
    r0603("R24", "100k", 33.5, 19.5, 0.0, "+3V3A", "AD8232_SDN", "C25803", "0603WAF1003T5E",
          "3.2 Front-End AD8232", "Pull-up SDN a +3V3A (activo en Prueba #1 sin MCU)")
    c0603("C14", "100nF", 33.5, 13.5, 0.0, "+3V3A", "GND", "C14663", "CC0603KRX7R9BB104", "YAGEO",
          "3.2 Front-End AD8232", "Desacoplo +VS del AD8232 (100 nF)")

    # ==========================================================================
    # BLOCK 3.3: ESP32-C3 ADC LEVEL SCALER (0-3.3 V -> 0-2.27 V) & RC PAD
    # ==========================================================================
    r0603("R23", "10k", 41.0, 22.0, 0.0, "AD8232_OUT", "ADC_EMG", "C25804", "0603WAF1002T5E",
          "3.3 Interfaz ADC ESP32-C3", "Divisor superior ADC (10 kOhm -> escala 3.3V a 2.27V)")
    r0603("R29", "22k", 45.5, 22.0, 0.0, "ADC_EMG", "GND", "C31850", "0603WAF2202T5E",
          "3.3 Interfaz ADC ESP32-C3", "Divisor inferior ADC (22 kOhm -> k=22/32=0.6875)")
    c0603("C13", "10nF", 45.5, 19.2, 0.0, "ADC_EMG", "GND", "C57112", "0603B103K500NT", "FH",
          "3.3 Interfaz ADC ESP32-C3", "Capacitor anti-aliasing y carga SAR ADC (10 nF, fc=2.3 kHz)")

    # ==========================================================================
    # BLOCK 3.4: POWER, USB-C, CHARGER, LOAD-SHARING POWER-PATH & 600 mA LDO
    # ==========================================================================
    # J3: JST-PH 2P Battery Header (bottom-left)
    c.append(Component(
        "J3", "JST-PH-2P", "JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical", 12.0, 41.5, 0.0,
        {"1": "VBAT_RAW", "2": "GND"},
        "C131337", "B2B-PH-K-S(LF)(SN)", "JST Sales America", "THT",
        "3.4 Alimentacion y Carga", "Conector bateria LiPo 1S 3.7 V >= 1000 mAh con PCM",
        is_tht=True,
    ))
    # SW1: MSK12C02 on bottom edge — switches U5_EN (< 1 uA!), ZERO power-path drop!
    # R33 (10k) in series with Pin 1 prevents any transient VSYS-GND short if SW1 is make-before-break.
    c.append(Component(
        "SW1", "MSK12C02", "SW_SPDT_Shouhan_MSK12C02", 24.5, 45.8, 0.0,
        {"1": "SW1_ON", "2": "U5_EN", "3": "GND", "SH": "GND"},
        "C431540", "MSK12C02", "SHOU HAN", "Extended",
        "3.4 Alimentacion y Carga", "Interruptor deslizable habilitacion LDO (conmuta U5_EN < 1 uA)",
    ))
    r0603("R33", "10k", 29.0, 42.5, 0.0, "VSYS", "SW1_ON", "C25804", "0603WAF1002T5E",
          "3.4 Alimentacion y Carga", "Proteccion serie SW1 Pin 1 contra corto make-before-break (10 kOhm)")
    # J2: USB-C 16-pin receptacle flush on bottom edge (Y=44.5)
    c.append(Component(
        "J2", "TYPE-C-31-M-12", "USB_C_Receptacle_HRO_TYPE-C-31-M-12", 42.0, 44.5, 0.0,
        {
            "A1": "GND", "B12": "GND", "A12": "GND", "B1": "GND", "SH": "GND",
            "A4": "VBUS_5V", "B9": "VBUS_5V", "A9": "VBUS_5V", "B4": "VBUS_5V",
            "A5": "USB_CC1", "B5": "USB_CC2",
            "A6": "USB_DP", "B6": "USB_DP",
            "A7": "USB_DN", "B7": "USB_DN",
            "A8": "", "B8": "",
        },
        "C165948", "TYPE-C-31-M-12", "HRO Electronics", "Extended",
        "3.4 Alimentacion y Carga", "Receptaculo USB-C 16 pines (carga 5V + USB 2.0 reversible)",
    ))
    r0603("R25", "5.1k", 34.5, 42.5, 0.0, "USB_CC1", "GND", "C23186", "0603WAF5101T5E",
          "3.4 Alimentacion y Carga", "Pull-down CC1 USB-C (5.1 kOhm 1%)")
    r0603("R26", "5.1k", 49.5, 42.5, 0.0, "USB_CC2", "GND", "C23186", "0603WAF5101T5E",
          "3.4 Alimentacion y Carga", "Pull-down CC2 USB-C (5.1 kOhm 1%)")

    # U6: TP4054-42-SOT25R (Promotional Extended, $0 fee, SOT-23-5)
    c.append(Component(
        "U6", "TP4054-42-SOT25R", "SOT-23-5", 29.0, 38.5, 0.0,
        {"1": "CHG_STAT", "2": "GND", "3": "VBAT_RAW", "4": "VBUS_5V", "5": "CHG_PROG"},
        "C32574", "TP4054-42-SOT25R", "Nanjing Extension", "Promotional",
        "3.4 Alimentacion y Carga", "Cargador lineal LiPo 1S (500 mA con R28=2k, $0 fee)",
    ))
    r0603("R28", "2k", 34.5, 39.5, 0.0, "CHG_PROG", "GND", "C22975", "0603WAF2001T5E",
          "3.4 Alimentacion y Carga", "Resistencia PROG TP4054 (2.0 kOhm -> I_chg = 500 mA)")
    r0603("R27", "1k", 20.5, 39.5, 0.0, "VBUS_5V", "CHG_LED_A", "C21190", "0603WAF1001T5E",
          "3.4 Alimentacion y Carga", "Limitadora LED de carga (1 kOhm)")
    c.append(Component(
        "D3", "LED_RED", "LED_0603_1608Metric", 20.5, 36.8, 0.0,
        {"1": "CHG_STAT", "2": "CHG_LED_A"},
        "C2286", "KT-0603R", "Hubei KENTO", "Basic",
        "3.4 Alimentacion y Carga", "LED indicador de carga LiPo (Rojo 0603, Pin 1=K)",
    ))
    c0603("C17", "4.7uF", 34.5, 36.5, 0.0, "VBUS_5V", "GND", "C19666", "GRM188R61E475KE11D", "Murata",
          "3.4 Alimentacion y Carga", "Desacoplo entrada VBUS cargador (4.7 uF)")
    c0603("C18", "4.7uF", 24.0, 41.2, 0.0, "VBAT_RAW", "GND", "C19666", "GRM188R61E475KE11D", "Murata",
          "3.4 Alimentacion y Carga", "Desacoplo salida VBAT cargador (4.7 uF)")

    # Load-Sharing Power-Path (100% JLCPCB Basic: B5819W + AO3401A + 100k!)
    c.append(Component(
        "D5", "B5819W", "D_SOD-123", 36.5, 34.0, 0.0,
        {"1": "VSYS", "2": "VBUS_5V"},  # Pin 1 = Cathode -> VSYS, Pin 2 = Anode -> VBUS_5V
        "C8598", "B5819W", "CJ", "Basic",
        "3.4 Alimentacion y Carga", "Diodo Schottky power-path USB 5V->VSYS (40V 1A, Basic)",
    ))
    c.append(Component(
        "Q1", "AO3401A", "SOT-23", 41.0, 30.5, 0.0,
        {"1": "VBUS_5V", "2": "VSYS", "3": "VBAT_RAW"},  # G=VBUS_5V, S=VSYS, D=VBAT_RAW
        "C15127", "AO3401A", "AOS", "Basic",
        "3.4 Alimentacion y Carga", "MOSFET canal-P load-sharing bateria/USB (4A 50mOhm, Basic)",
    ))
    r0603("R32", "100k", 47.0, 35.0, 0.0, "VBUS_5V", "GND", "C25803", "0603WAF1003T5E",
          "3.4 Alimentacion y Carga", "Pull-down compuerta Q1 cuando USB-C esta desconectado (100 kOhm)")

    # U5: AP2112K-3.3TRG1 (600 mA, low-noise, SOT-23-5; drop-in ME6211C33M5G-N)
    c.append(Component(
        "U5", "AP2112K-3.3TRG1", "SOT-23-5", 46.5, 29.0, 0.0,
        {"1": "VSYS", "2": "GND", "3": "U5_EN", "4": "", "5": "+3V3"},
        "C51118", "AP2112K-3.3TRG1", "Diodes Incorporated", "Extended",
        "3.4 Alimentacion y Carga", "Regulador LDO 3.3 V 600 mA bajo ruido (compatible ME6211C33M5G-N)",
    ))
    c0805("C19", "10uF", 41.0, 26.5, 0.0, "VSYS", "GND", "C15850", "GRM21BR61C106KE15L", "Murata",
          "3.4 Alimentacion y Carga", "Capacitor entrada LDO VSYS (10 uF 0805)")
    c0805("C20", "10uF", 51.5, 29.0, 0.0, "+3V3", "GND", "C15850", "GRM21BR61C106KE15L", "Murata",
          "3.4 Alimentacion y Carga", "Capacitor salida LDO +3V3 (10 uF 0805)")
    c0603("C21", "100nF", 51.5, 26.0, 0.0, "+3V3", "GND", "C14663", "CC0603KRX7R9BB104", "YAGEO",
          "3.4 Alimentacion y Carga", "Desacoplo HF salida LDO +3V3 (100 nF)")

    # Analog rail ferrite isolation (+3V3 -> FB1 -> +3V3A)
    c.append(Component(
        "FB1", "BLM18PG121SN1D", "R_0603_1608Metric", 40.5, 16.0, 0.0,
        {"1": "+3V3", "2": "+3V3A"},
        "C14709", "BLM18PG121SN1D", "Murata", "Basic",
        "3.4 Alimentacion y Carga", "Ferrita aislamiento analogico/digital +3V3 -> +3V3A (120 Ohm @ 100MHz)",
    ))
    c0805("C22", "10uF", 35.5, 16.0, 0.0, "+3V3A", "GND", "C15850", "GRM21BR61C106KE15L", "Murata",
          "3.4 Alimentacion y Carga", "Filtro riel analogico +3V3A (10 uF 0805)")
    c0603("C23", "100nF", 35.5, 10.8, 0.0, "+3V3A", "GND", "C14663", "CC0603KRX7R9BB104", "YAGEO",
          "3.4 Alimentacion y Carga", "Desacoplo HF riel analogico +3V3A (100 nF)")

    # Battery Voltage Sense Divider (330k / 330k + 100nF -> VBAT/2 on GPIO3, 6.3 uA standby)
    r0603("R30", "330k", 52.0, 35.5, 0.0, "VBAT_RAW", "VBAT_ADC", "C23137", "0603WAF3303T5E",
          "3.4 Alimentacion y Carga", "Divisor bateria superior (330 kOhm, consumo reposo 6.3 uA)")
    r0603("R31", "330k", 52.0, 38.2, 0.0, "VBAT_ADC", "GND", "C23137", "0603WAF3303T5E",
          "3.4 Alimentacion y Carga", "Divisor bateria inferior (330 kOhm -> VBAT/2 <= 2.1 V)")
    c0603("C24", "100nF", 52.0, 41.0, 0.0, "VBAT_ADC", "GND", "C14663", "CC0603KRX7R9BB104", "YAGEO",
          "3.4 Alimentacion y Carga", "Filtro RC muestreo ADC bateria (100 nF)")

    # ==========================================================================
    # BLOCK 3.5: ESP32-C3-WROOM-02-N4 (BLE 5.0 + NATIVE USB) & STRAPPING
    # ==========================================================================
    # Official KiCad footprint at rot=270:
    #   Pin 1..9 along TOP edge (Y = 23.0 - 8.75 = 14.25, X = 69.5 .. 57.5)
    #   Pin 10..18 along BOTTOM edge (Y = 23.0 + 8.75 = 31.75, X = 57.5 .. 69.5)
    #   Antenna protrudes to RIGHT edge X = 70.6 .. 78.0 mm (built-in keepout zone!)
    c.append(Component(
        "U4", "ESP32-C3-WROOM-02-N4", "ESP32-C3-WROOM-02", 63.5, 23.0, 270.0,
        {
            "1": "+3V3",
            "2": "ESP_EN",
            "3": "ADC_EMG",     # GPIO4 / ADC1_CH4
            "4": "LO_P",        # GPIO5
            "5": "LO_N",        # GPIO6
            "6": "AD8232_SDN",  # GPIO7
            "7": "ESP_IO8",     # GPIO8 strapping (10k pull-up)
            "8": "ESP_BOOT",    # GPIO9 strapping / BOOT (10k pull-up + SW3)
            "9": "GND",
            "10": "LED_DRV",    # GPIO10 (non-strapping status LED!)
            "11": "",           # RXD0/GPIO20 NC (FIXED!)
            "12": "",           # TXD0/GPIO21 NC (FIXED!)
            "13": "USB_DN",     # GPIO18 native USB D-
            "14": "USB_DP",     # GPIO19 native USB D+
            "15": "VBAT_ADC",   # GPIO3 / ADC1_CH3
            "16": "ESP_IO2",    # GPIO2 strapping (10k pull-up -> HIGH at boot! FIXED!)
            "17": "",           # GPIO1 NC (FIXED!)
            "18": "",           # GPIO0 NC (FIXED!)
            "19": "GND",        # Thermal EPAD
        },
        "C2934560", "ESP32-C3-WROOM-02-N4", "Espressif Systems", "Extended",
        "3.5 ESP32-C3 y USB Nativo", "MCU RISC-V BLE 5.0 + USB-Serial/JTAG nativo (4 MB Flash)",
    ))

    # Decoupling right at Pin 1 (+3V3) and reset RC at Pin 2 (EN) — leaving wide highway above U4 pins
    c0805("C28", "22uF", 66.5, 6.5, 0.0, "+3V3", "GND", "C45783", "CL21A226MAQNNNE", "Samsung",
          "3.5 ESP32-C3 y USB Nativo", "Capacitor reservorio picos RF BLE (22 uF 0805)")
    c0603("C29", "100nF", 61.5, 6.5, 0.0, "+3V3", "GND", "C14663", "CC0603KRX7R9BB104", "YAGEO",
          "3.5 ESP32-C3 y USB Nativo", "Desacoplo HF ESP32-C3 Pin 1 (100 nF)")
    r0603("R36", "10k", 56.5, 6.5, 0.0, "+3V3", "ESP_EN", "C25804", "0603WAF1002T5E",
          "3.5 ESP32-C3 y USB Nativo", "Pull-up EN (CHIP_PU) a +3V3 (10 kOhm)")
    c0603("C27", "1uF", 56.5, 3.8, 0.0, "ESP_EN", "GND", "C15849", "CL10A105KB8NNNC", "Samsung",
          "3.5 ESP32-C3 y USB Nativo", "Capacitor retardo arranque EN (1 uF)")
    r0603("R39", "10k", 51.5, 6.5, 0.0, "+3V3", "ESP_IO8", "C25804", "0603WAF1002T5E",
          "3.5 ESP32-C3 y USB Nativo", "Pull-up strapping GPIO8 a +3V3 (10 kOhm)")
    r0603("R37", "10k", 51.5, 9.5, 0.0, "+3V3", "ESP_BOOT", "C25804", "0603WAF1002T5E",
          "3.5 ESP32-C3 y USB Nativo", "Pull-up strapping GPIO9 / BOOT a +3V3 (10 kOhm)")
    r0603("R40", "10k", 67.5, 36.5, 0.0, "+3V3", "ESP_IO2", "C25804", "0603WAF1002T5E",
          "3.5 ESP32-C3 y USB Nativo", "Pull-up strapping obligatorio GPIO2 a +3V3 (10 kOhm)")

    # Status LED on GPIO10 (non-strapping!)
    r0603("R38", "1k", 57.0, 36.5, 0.0, "LED_DRV", "STATUS_LED_A", "C21190", "0603WAF1001T5E",
          "3.5 ESP32-C3 y USB Nativo", "Resistencia LED de estado en GPIO10 (1 kOhm)")
    c.append(Component(
        "D4", "LED_WHITE", "LED_0603_1608Metric", 62.0, 36.5, 0.0,
        {"1": "GND", "2": "STATUS_LED_A"},
        "C2290", "KT-0603W", "Hubei KENTO", "Basic",
        "3.5 ESP32-C3 y USB Nativo", "LED indicador de estado BLE/adquisicion (Blanco 0603, Pin 1=K)",
    ))

    # Tactile push buttons (official 4-pad XKB TS-1187A-B-A-B, JLCPCB Basic C318884!)
    c.append(Component(
        "SW2", "SW_EN", "SW_Push_1P1T_XKB_TS-1187A", 43.0, 6.5, 0.0,
        {"1": "ESP_EN", "2": "GND"},
        "C318884", "TS-1187A-B-A-B", "XKB Connectivity", "Basic",
        "3.5 ESP32-C3 y USB Nativo", "Pulsador tactil SMD reinicio manual EN (Basic)",
    ))
    c.append(Component(
        "SW3", "SW_BOOT", "SW_Push_1P1T_XKB_TS-1187A", 61.5, 43.0, 0.0,
        {"1": "ESP_BOOT", "2": "GND"},
        "C318884", "TS-1187A-B-A-B", "XKB Connectivity", "Basic",
        "3.5 ESP32-C3 y USB Nativo", "Pulsador tactil SMD modo descarga BOOT/GPIO9 (Basic)",
    ))

    # ==========================================================================
    # SECTION 4: TEST POINTS (DNP bare pads) & M3 MOUNTING HOLES (DNP)
    # ==========================================================================
    tps = [
        ("TP1", "TP_VREF", 27.5, 6.0, "VREF", "Punto de prueba VREF (1.65 V)"),
        ("TP2", "TP_AD8232_OUT", 36.5, 25.5, "AD8232_OUT", "Punto de prueba salida AD8232 (21.6-467 Hz)"),
        ("TP3", "TP_ADC_EMG", 49.5, 19.2, "ADC_EMG", "Punto de prueba entrada ADC GPIO4 (0-2.27 V)"),
        ("TP4", "TP_3V3", 51.5, 22.5, "+3V3", "Punto de prueba riel regulado +3.3 V"),
        ("TP5", "TP_VSYS", 36.5, 28.0, "VSYS", "Punto de prueba bus power-path VSYS"),
        ("TP6", "TP_VBAT", 16.5, 34.5, "VBAT_RAW", "Punto de prueba voltaje de bateria LiPo"),
        ("TP7", "TP_GND", 14.5, 7.5, "GND", "Punto de prueba tierra GND"),
    ]
    for ref, val, tx, ty, net, desc in tps:
        c.append(Component(
            ref, val, "TestPoint_Pad_D1.5mm", tx, ty, 0.0, {"1": net},
            "DNP", "TestPad_1.5mm", "PCB Pad", "DNP", "4. Puntos de Prueba y Montaje", desc, is_dnp=True,
        ))

    # Isolated NPTH M3 mounting holes (better electrical isolation for subject-worn enclosure)
    for ref, hx, hy in (("H1", 4.0, 4.0), ("H2", 74.0, 4.0), ("H3", 4.0, 44.0), ("H4", 74.0, 44.0)):
        c.append(Component(
            ref, "MountingHole_M3", "MountingHole_3.2mm_M3", hx, hy, 0.0, {},
            "DNP", "M3_NPTH", "Hardware", "DNP", "4. Puntos de Prueba y Montaje",
            "Orificio de montaje M3 aislado (NPTH 3.2 mm)", is_dnp=True,
        ))

    return c


# ------------------------------------------------------------------------------
# World Pad Geometry & 2-Layer Obstacle-Aware A* Router
# ------------------------------------------------------------------------------
@dataclass
class WorldPad:
    ref: str
    pnum: str
    net: str
    wx: float       # Board X [0..BOARD_W]
    wy: float       # Board Y [0..BOARD_H]
    w: float        # Axis-aligned width in board frame
    h: float        # Axis-aligned height in board frame
    is_th: bool     # True for thru_hole or np_thru_hole
    is_npth: bool
    has_copper: bool


def transform_pad(comp: Component, pad: ExtractedPad) -> Tuple[float, float, float, float]:
    """KiCad CCW rotation in Y-down coordinates: (x', y') = (x cos t + y sin t, -x sin t + y cos t)."""
    rad = math.radians(comp.rot)
    ct, st = math.cos(rad), math.sin(rad)
    wx = comp.x + pad.lx * ct + pad.ly * st
    wy = comp.y - pad.lx * st + pad.ly * ct
    total_rot = (comp.rot + pad.pad_rot) % 180.0
    if abs(total_rot - 90.0) < 45.0:
        return wx, wy, pad.h, pad.w
    return wx, wy, pad.w, pad.h


def collect_world_pads(comps: List[Component], mods: Dict[str, str]) -> List[WorldPad]:
    parsed = {name: parse_footprint_pads(txt) for name, txt in mods.items()}
    wpads: List[WorldPad] = []
    for comp in comps:
        for ep in parsed[comp.fp_name]:
            wx, wy, w, h = transform_pad(comp, ep)
            net = comp.pin_nets.get(ep.number, "") if ep.number else ""
            wpads.append(WorldPad(
                ref=comp.ref, pnum=ep.number, net=net, wx=wx, wy=wy, w=w, h=h,
                is_th=(ep.ptype in ("thru_hole", "np_thru_hole")),
                is_npth=(ep.ptype == "np_thru_hole"),
                has_copper=ep.has_copper,
            ))
    return wpads


def prune_dangling_segments(segments, pad_pts: Set[Tuple[float, float]], via_pts: Set[Tuple[float, float]]):
    seen = set()
    segs = []
    for net, x1, y1, x2, y2, w, lyr in segments:
        p1 = (round(x1, 3), round(y1, 3))
        p2 = (round(x2, 3), round(y2, 3))
        if p1 == p2:
            continue
        key = (net, lyr, min(p1, p2), max(p1, p2))
        if key not in seen:
            seen.add(key)
            segs.append((net, x1, y1, x2, y2, w, lyr))
    changed = True
    while changed:
        changed = False
        deg: Dict[Tuple[str, str, float, float], int] = defaultdict(int)
        for net, x1, y1, x2, y2, w, lyr in segs:
            deg[(net, lyr, round(x1, 3), round(y1, 3))] += 1
            deg[(net, lyr, round(x2, 3), round(y2, 3))] += 1
        kept = []
        for seg in segs:
            net, x1, y1, x2, y2, w, lyr = seg
            xy1 = (round(x1, 3), round(y1, 3))
            xy2 = (round(x2, 3), round(y2, 3))
            d1 = deg[(net, lyr, *xy1)] == 1 and xy1 not in pad_pts and xy1 not in via_pts
            d2 = deg[(net, lyr, *xy2)] == 1 and xy2 not in pad_pts and xy2 not in via_pts
            if d1 or d2:
                changed = True
            else:
                kept.append(seg)
        segs = kept
    return segs


def merge_colinear_segments(segments):
    merged = []
    for seg in segments:
        net, x1, y1, x2, y2, w, lyr = seg
        if math.hypot(x2 - x1, y2 - y1) < 1e-5:
            continue
        if merged:
            pnet, px1, py1, px2, py2, pw, plyr = merged[-1]
            if (pnet == net and plyr == lyr and abs(pw - w) < 1e-4
                    and abs(px2 - x1) < 1e-4 and abs(py2 - y1) < 1e-4):
                dx1, dy1 = px2 - px1, py2 - py1
                dx2, dy2 = x2 - x1, y2 - y1
                if abs(dx1 * dy2 - dy1 * dx2) < 1e-5 and (dx1 * dx2 + dy1 * dy2) > 0:
                    merged[-1] = (net, px1, py1, x2, y2, w, lyr)
                    continue
        merged.append(seg)
    return merged


def route_board(comps: List[Component], wpads: List[WorldPad]):
    """2-layer obstacle-aware A* router with 0.25 mm grid and fine-pitch fanouts."""
    STEP = 0.25
    NX = int(round(BOARD_W / STEP)) + 1
    NY = int(round(BOARD_H / STEP)) + 1

    def to_grid(x: float, y: float) -> Tuple[int, int]:
        return int(round(x / STEP)), int(round(y / STEP))

    def to_mm(gx: int, gy: int) -> Tuple[float, float]:
        return round(gx * STEP, 4), round(gy * STEP, 4)

    # Antenna keepout box (U4 at X=63.5, Y=23.0, rot=270 -> antenna X >= 70.5, Y in [9.0..37.0])
    def in_keepout(x: float, y: float) -> bool:
        return x >= 70.0 and 8.5 <= y <= 37.5

    pad_blocked_track: List[Dict[Tuple[int, int], Set[str]]] = [defaultdict(set), defaultdict(set)]
    pad_blocked_via: Dict[Tuple[int, int], Set[str]] = defaultdict(set)

    # Compute escape grid points for fine-pitch ICs / connectors
    comp_map = {c.ref: c for c in comps}
    net_pads: Dict[str, List[Tuple[str, str, float, float, int, int, bool, float]]] = defaultdict(list)
    all_copper_pads: List[Tuple[WorldPad, int, int, int, int, float]] = []
    pad_pts: Set[Tuple[float, float]] = set()

    # For J2 USB-C, stagger signal escapes so 0.5 mm pitch fans out cleanly around A5/B5/D+/D-
    usb_escape_rows = {
        "A1": 3, "B12": 3, "A4": 9, "B9": 9, "A5": 6, "B8": 2,
        "B7": 12, "A6": 15, "A7": 12, "B6": 15, "A8": 2, "B5": 6,
        "A9": 9, "B4": 9, "A12": 3, "B1": 3,
    }
    qfn_escape = {
        "1": (-4, 0), "2": (-6, 0), "3": (-8, 0), "4": (-6, 0), "5": (-4, 0),
        "6": (0, 4), "7": (0, 6), "8": (0, 8), "9": (0, 6), "10": (0, 4),
        "11": (4, 0), "12": (10, 0), "13": (6, 0), "14": (4, 0), "15": (4, 0),
        "16": (0, -4), "17": (0, -6), "18": (0, -8), "19": (0, -6), "20": (0, -4),
    }

    # Deduplicate overlapping USB-C pads that share exact (x,y) (e.g. A1/B12, A4/B9, A9/B4, A12/B1)
    seen_xy_net: Set[Tuple[str, float, float]] = set()

    for wp in wpads:
        if not wp.has_copper:
            continue
        gx0, gy0 = to_grid(wp.wx, wp.wy)
        # Mark clearance around EVERY pad/hole (including NC and NPTH!)
        owner_tag = wp.net if wp.net else f"__BLOCK_{wp.ref}_{wp.pnum}_{gx0}_{gy0}"
        hw, hh = wp.w / 2.0, wp.h / 2.0
        # 0.15 mm clearance + 0.125 mm half-power-track = 0.275 mm; NPTH needs 0.25 hole_clr + 0.125 = 0.375 mm
        margin_t = 0.42 if wp.is_npth else 0.30
        margin_v = 0.52
        gx_min = max(1, int(math.floor((wp.wx - hw - margin_v) / STEP)))
        gx_max = min(NX - 2, int(math.ceil((wp.wx + hw + margin_v) / STEP)))
        gy_min = max(1, int(math.floor((wp.wy - hh - margin_v) / STEP)))
        gy_max = min(NY - 2, int(math.ceil((wp.wy + hh + margin_v) / STEP)))
        for gx in range(gx_min, gx_max + 1):
            for gy in range(gy_min, gy_max + 1):
                x, y = to_mm(gx, gy)
                dx = max(0.0, abs(x - wp.wx) - hw)
                dy = max(0.0, abs(y - wp.wy) - hh)
                dist = math.hypot(dx, dy)
                if dist < margin_t:
                    pad_blocked_track[0][(gx, gy)].add(owner_tag)
                    if wp.is_th:
                        pad_blocked_track[1][(gx, gy)].add(owner_tag)
                if dist < margin_v:
                    pad_blocked_via[(gx, gy)].add(owner_tag)

        if not wp.net or wp.is_npth:
            continue
        # Skip duplicate pads at exact same coordinates (e.g., USB-C A1/B12)
        xy_key = (wp.net, round(wp.wx, 3), round(wp.wy, 3))
        if xy_key in seen_xy_net:
            continue
        seen_xy_net.add(xy_key)

        pad_pts.add((round(wp.wx, 3), round(wp.wy, 3)))
        egx, egy = gx0, gy0
        fan_w = 0.18
        if wp.ref == "U1" and wp.pnum in qfn_escape:
            dx_g, dy_g = qfn_escape[wp.pnum]
            egx, egy = gx0 + dx_g, gy0 + dy_g
            fan_w = 0.15
        elif wp.ref == "J2" and wp.pnum in usb_escape_rows:
            egy = gy0 - usb_escape_rows[wp.pnum]
            fan_w = 0.15
        elif wp.ref in ("U5", "U6"):
            cx, cy = comp_map[wp.ref].x, comp_map[wp.ref].y
            egx = gx0 - 5 if wp.wx < cx else gx0 + 5
            if wp.wy < cy - 0.3:
                egy = gy0 - 2
            elif wp.wy > cy + 0.3:
                egy = gy0 + 2
        elif wp.ref in ("D1", "D2", "Q1"):
            cx, cy = comp_map[wp.ref].x, comp_map[wp.ref].y
            egx = gx0 - 5 if wp.wx < cx else gx0 + 5
            if wp.wy < cy - 0.3:
                egy = gy0 - 2
            elif wp.wy > cy + 0.3:
                egy = gy0 + 2
        elif wp.ref == "SW1" and wp.pnum in ("1", "2", "3"):
            egy = gy0 - 5
        elif wp.ref == "U4" and wp.pnum != "19":
            cy = comp_map["U4"].y
            stagger = 10 if (int(wp.pnum) % 2 == 0) else 6
            egy = gy0 - stagger if wp.wy < cy else gy0 + stagger

        net_pads[wp.net].append((wp.ref, wp.pnum, wp.wx, wp.wy, egx, egy, wp.is_th, fan_w))
        all_copper_pads.append((wp, gx0, gy0, egx, egy, fan_w))

    occ_track: List[Dict[Tuple[int, int], str]] = [{}, {}]
    occ_via: Dict[Tuple[int, int], str] = {}
    segments: List[Tuple[str, float, float, float, float, float, str]] = []
    vias: List[Tuple[str, float, float, float, float]] = []

    # Emit short fanout stub segments from pad center -> escape point
    for wp, gx0, gy0, egx, egy, fan_w in all_copper_pads:
        mx0, my0 = to_mm(gx0, gy0)
        if math.hypot(wp.wx - mx0, wp.wy - my0) > 1e-4:
            segments.append((wp.net, wp.wx, wp.wy, mx0, my0, fan_w, "F.Cu"))
        occ_track[0][(gx0, gy0)] = wp.net
        if wp.is_th:
            occ_track[1][(gx0, gy0)] = wp.net
        if (egx, egy) != (gx0, gy0):
            # Route orthogonal L-stub (horizontal first for SOTs, vertical first for row headers)
            mid_x, mid_y = egx, gy0
            if wp.ref in ("U5", "U6", "D1", "D2", "Q1"):
                waypoints = [(egx, gy0), (egx, egy)] if egy != gy0 else [(egx, egy)]
            else:
                waypoints = [(gx0, egy), (egx, egy)] if egx != gx0 else [(egx, egy)]
            px, py = gx0, gy0
            for wx_t, wy_t in waypoints:
                steps = max(abs(wx_t - px), abs(wy_t - py))
                for s in range(1, steps + 1):
                    sx = px + int(round((wx_t - px) * s / steps))
                    sy = py + int(round((wy_t - py) * s / steps))
                    m1x, m1y = to_mm(px, py) if s == 1 else to_mm(prev_sx, prev_sy)
                    m2x, m2y = to_mm(sx, sy)
                    segments.append((wp.net, m1x, m1y, m2x, m2y, fan_w, "F.Cu"))
                    occ_track[0][(sx, sy)] = wp.net
                    prev_sx, prev_sy = sx, sy
                px, py = wx_t, wy_t

    def can_use_track(layer: int, gx: int, gy: int, net: str) -> bool:
        if gx < 3 or gx >= NX - 3 or gy < 3 or gy >= NY - 3:
            return False
        x, y = to_mm(gx, gy)
        if in_keepout(x, y):
            return False
        owners = pad_blocked_track[layer].get((gx, gy))
        if owners and any(o != net for o in owners):
            return False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                nb = (gx + dx, gy + dy)
                t_net = occ_track[layer].get(nb)
                if t_net is not None and t_net != net:
                    return False
        # Keep >= 0.55 mm center-to-center from any foreign via (r=0.25 + half_track=0.125 + clr=0.15 = 0.525 mm)
        for dx in (-2, -1, 0, 1, 2):
            for dy in (-2, -1, 0, 1, 2):
                if dx * dx + dy * dy <= 4:
                    v_net = occ_via.get((gx + dx, gy + dy))
                    if v_net is not None and v_net != net:
                        return False
        return True

    def can_use_via(gx: int, gy: int, net: str, allow_same_pad: bool = False) -> bool:
        if gx < 4 or gx >= NX - 4 or gy < 4 or gy >= NY - 4:
            return False
        x, y = to_mm(gx, gy)
        if in_keepout(x, y):
            return False
        owners = pad_blocked_via.get((gx, gy))
        if owners and any(o != net for o in owners):
            return False
        if not allow_same_pad:
            owners0 = pad_blocked_track[0].get((gx, gy))
            if owners0 and any(o != net for o in owners0):
                return False
        for dx in (-2, -1, 0, 1, 2):
            for dy in (-2, -1, 0, 1, 2):
                if dx * dx + dy * dy <= 4:
                    nb = (gx + dx, gy + dy)
                    for lyr in (0, 1):
                        t_net = occ_track[lyr].get(nb)
                        if t_net is not None and t_net != net:
                            return False
        # Keep >= 0.70 mm center-to-center between ANY two vias (including same-net GND -> 0.40 mm hole-to-hole!)
        for dx in (-3, -2, -1, 0, 1, 2, 3):
            for dy in (-3, -2, -1, 0, 1, 2, 3):
                if dx * dx + dy * dy <= 8:
                    if (gx + dx, gy + dy) in occ_via:
                        return False
        return True

    power_nets = {"VBUS_5V", "VBAT_RAW", "VSYS", "+3V3", "+3V3A"}
    non_gnd_nets = [n for n in net_pads if n != "GND"]

    def net_span(n: str) -> float:
        pts = net_pads[n]
        xs = [p[2] for p in pts]
        ys = [p[3] for p in pts]
        return (max(xs) - min(xs)) + (max(ys) - min(ys))

    # Route fine-pitch / short analog nets first, then buses, then power rails
    non_gnd_nets.sort(key=lambda n: (n in power_nets, len(net_pads[n]) > 5, net_span(n)))

    unrouted = []
    for net in non_gnd_nets:
        pads = net_pads[net]
        if len(pads) < 2:
            continue
        track_w = 0.25 if net in power_nets else 0.20
        connected: Set[Tuple[int, int, int]] = {(pads[0][4], pads[0][5], 0)}
        if pads[0][6]:
            connected.add((pads[0][4], pads[0][5], 1))

        remaining = list(pads[1:])
        while remaining:
            remaining.sort(key=lambda p: min(abs(p[4] - cx) + abs(p[5] - cy) for cx, cy, _ in connected))
            target = remaining.pop(0)
            tgx, tgy, t_th = target[4], target[5], target[6]
            target_states = {(tgx, tgy, 0)}
            if t_th:
                target_states.add((tgx, tgy, 1))

            pq = []
            g_score: Dict[Tuple[int, int, int], float] = {}
            parent: Dict[Tuple[int, int, int], Optional[Tuple[int, int, int]]] = {}
            for st in connected:
                g_score[st] = 0.0
                parent[st] = None
                heapq.heappush(pq, (abs(st[0] - tgx) + abs(st[1] - tgy), st))

            found = None
            while pq:
                _, cur = heapq.heappop(pq)
                if cur in target_states:
                    found = cur
                    break
                cx, cy, cl = cur
                cur_g = g_score[cur]
                step_cost = 1.0 if cl == 0 else 1.8
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = cx + dx, cy + dy
                    nxt = (nx, ny, cl)
                    if nxt not in target_states and not can_use_track(cl, nx, ny, net):
                        continue
                    ng = cur_g + step_cost
                    if ng < g_score.get(nxt, 1e18):
                        g_score[nxt] = ng
                        parent[nxt] = cur
                        heapq.heappush(pq, (ng + abs(nx - tgx) + abs(ny - tgy), nxt))
                nl = 1 - cl
                nxt_v = (cx, cy, nl)
                if can_use_via(cx, cy, net):
                    ng = cur_g + 7.5
                    if ng < g_score.get(nxt_v, 1e18):
                        g_score[nxt_v] = ng
                        parent[nxt_v] = cur
                        heapq.heappush(pq, (ng + abs(cx - tgx) + abs(cy - tgy), nxt_v))

            if found is None:
                print(f"[WARN] Could not route net '{net}' to {target[0]}.{target[1]}")
                unrouted.append((net, target[0], target[1]))
                continue

            path = []
            curr = found
            while curr is not None:
                path.append(curr)
                curr = parent[curr]
            path.reverse()

            for st in path:
                connected.add(st)
                occ_track[st[2]][(st[0], st[1])] = net
            for i in range(len(path) - 1):
                x1, y1, l1 = path[i]
                x2, y2, l2 = path[i + 1]
                if l1 != l2:
                    occ_via[(x1, y1)] = net
                    occ_track[0][(x1, y1)] = net
                    occ_track[1][(x1, y1)] = net
                    vx, vy = to_mm(x1, y1)
                    vias.append((net, vx, vy, 0.50, 0.30))
                else:
                    m1x, m1y = to_mm(x1, y1)
                    m2x, m2y = to_mm(x2, y2)
                    lyr = "F.Cu" if l1 == 0 else "B.Cu"
                    segments.append((net, m1x, m1y, m2x, m2y, track_w, lyr))

    # Tie every SMD GND pad cleanly to the B.Cu ground plane via a nearby 0.50/0.30 mm via
    gnd_vias = 0
    for ref, pnum, px, py, egx, egy, is_th, _ in net_pads["GND"]:
        if is_th or (ref == "U4" and pnum == "19"):  # U4 EPAD already has built-in thermal vias!
            continue
        q = [(egx, egy)]
        vis = {(egx, egy): None}
        chosen = None
        for curr in q:
            cx, cy = curr
            if can_use_via(cx, cy, "GND", allow_same_pad=True):
                chosen = curr
                break
            if abs(cx - egx) + abs(cy - egy) >= 22:
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nb = (cx + dx, cy + dy)
                if nb not in vis and can_use_track(0, nb[0], nb[1], "GND"):
                    vis[nb] = curr
                    q.append(nb)
        if chosen is not None:
            curr = chosen
            while vis[curr] is not None:
                prev = vis[curr]
                m1x, m1y = to_mm(*prev)
                m2x, m2y = to_mm(*curr)
                segments.append(("GND", m1x, m1y, m2x, m2y, 0.20, "F.Cu"))
                occ_track[0][curr] = "GND"
                curr = prev
            occ_via[chosen] = "GND"
            occ_track[0][chosen] = "GND"
            occ_track[1][chosen] = "GND"
            vx, vy = to_mm(*chosen)
            vias.append(("GND", vx, vy, 0.50, 0.30))
            gnd_vias += 1
        else:
            print(f"[WARN] No nearby GND via found for {ref}.{pnum}")

    via_pts = {(round(vx, 3), round(vy, 3)) for _, vx, vy, _, _ in vias}
    segments = prune_dangling_segments(segments, pad_pts, via_pts)
    segments = merge_colinear_segments(segments)
    print(f"[Router] segments={len(segments)}, vias={len(vias)} (GND={gnd_vias}), unrouted={len(unrouted)}")
    return segments, vias, unrouted


# ------------------------------------------------------------------------------
# KiCad 10 File Writers (Project, Symbol Lib, Schematic, PCB)
# ------------------------------------------------------------------------------
def write_kicad_tables_and_project():
    (KICAD_DIR / "sym-lib-table").write_text(
        '(sym_lib_table\n  (version 7)\n'
        '  (lib (name "sEMG_Parts")(type "KiCad")(uri "${KIPRJMOD}/libs/sEMG_Parts.kicad_sym")(options "")(descr "sEMG Rev 2.0 Symbols"))\n)\n',
        encoding="utf-8",
    )
    (KICAD_DIR / "fp-lib-table").write_text(
        '(fp_lib_table\n  (version 7)\n'
        '  (lib (name "sEMG_Footprints")(type "KiCad")(uri "${KIPRJMOD}/libs/sEMG_Footprints.pretty")(options "")(descr "sEMG Rev 2.0 Official IPC-7351 Footprints"))\n)\n',
        encoding="utf-8",
    )
    pro_data = {
        "board": {
            "design_settings": {
                "defaults": {
                    "board_outline_line_width": 0.15,
                    "copper_line_width": 0.20,
                    "zone_clearance": 0.20,
                },
                "rules": {
                    "min_clearance": 0.127,          # 5 mil JLCPCB 2-layer standard
                    "min_track_width": 0.127,        # 5 mil JLCPCB 2-layer standard
                    "min_via_annular_width": 0.10,
                    "min_via_diameter": 0.45,
                    "min_through_hole_diameter": 0.25,
                    "min_copper_edge_clearance": 0.30,
                },
            }
        },
        "meta": {"filename": "sEMG_ESP32C3_AD8232.kicad_pro", "version": 1},
        "net_settings": {
            "classes": [
                {
                    "name": "Default",
                    "clearance": 0.15,
                    "track_width": 0.20,
                    "via_diameter": 0.50,
                    "via_drill": 0.30,
                },
                {
                    "name": "Power",
                    "clearance": 0.20,
                    "track_width": 0.30,
                    "via_diameter": 0.60,
                    "via_drill": 0.30,
                },
            ]
        },
    }
    (KICAD_DIR / "sEMG_ESP32C3_AD8232.kicad_pro").write_text(json.dumps(pro_data, indent=2), encoding="utf-8")


def write_schematic_and_symbols(comps: List[Component]):
    sym_defs = []
    seen_syms: Dict[str, Component] = {}

    def sym_key_for(comp: Component) -> str:
        prefix = comp.ref.rstrip("0123456789")
        return f"{prefix}_{comp.fp_name}"

    for comp in comps:
        sk = sym_key_for(comp)
        if sk not in seen_syms:
            seen_syms[sk] = comp

    for sk, sample in seen_syms.items():
        pins = list(sample.pin_nets.keys())
        n = len(pins)
        half = (n + 1) // 2
        box_h = max(2.54 * (half + 1), 5.08)
        pin_blocks = []
        for idx, pnum in enumerate(pins):
            if idx < half:
                px, py, rot_p = -7.62, (half / 2.0 - idx) * 2.54, 0
            else:
                px, py, rot_p = +7.62, ((idx - half) - (n - half) / 2.0) * 2.54, 180
            pin_blocks.append(
                f'      (pin passive line (at {px:.2f} {py:.2f} {rot_p}) (length 2.54)\n'
                f'        (name "{pnum}" (effects (font (size 1.0 1.0))))\n'
                f'        (number "{pnum}" (effects (font (size 1.0 1.0))))\n'
                f'      )'
            )
        sym_defs.append(
            f'  (symbol "{sk}" (in_bom {"no" if sample.is_dnp else "yes"}) (on_board yes)\n'
            f'    (property "Reference" "{sample.ref.rstrip("0123456789")}" (at 0 {box_h + 1.27:.2f} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Value" "{sample.value}" (at 0 {-box_h - 1.27:.2f} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Footprint" "sEMG_Footprints:{sample.fp_name}" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))\n'
            f'    (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))\n'
            f'    (symbol "{sk}_0_1"\n'
            f'      (rectangle (start -5.08 {-box_h:.2f}) (end 5.08 {box_h:.2f})\n'
            f'        (stroke (width 0.254) (type default)) (fill (type background))\n'
            f'      )\n'
            f'    )\n'
            f'    (symbol "{sk}_1_1"\n'
            + "\n".join(pin_blocks)
            + "\n    )\n  )"
        )

    (LIBS_DIR / "sEMG_Parts.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20220914) (generator emg_pcb_rev2)\n' + "\n".join(sym_defs) + "\n)\n",
        encoding="utf-8",
    )

    # Schematic sheet with global labels on every connected pin & no_connect on NC pins
    sch_instances = []
    sch_wires = []
    sch_labels = []
    sch_ncs = []
    for idx, comp in enumerate(comps):
        col = idx % 8
        row = idx // 8
        sx = 45.72 + col * 45.72
        sy = 40.64 + row * 40.64
        sk = sym_key_for(comp)
        pins = list(comp.pin_nets.items())
        n = len(pins)
        half = (n + 1) // 2
        pin_uuids = []
        for p_idx, (pnum, net) in enumerate(pins):
            pu = deterministic_uuid(f"sch_pin_{comp.ref}_{pnum}")
            pin_uuids.append(f'    (pin "{pnum}" (uuid {pu}))')
            if p_idx < half:
                px, py = sx - 7.62, sy - (half / 2.0 - p_idx) * 2.54
                wx, l_rot = px - 5.08, 180
            else:
                px, py = sx + 7.62, sy - ((p_idx - half) - (n - half) / 2.0) * 2.54
                wx, l_rot = px + 5.08, 0
            if not net:
                nc_u = deterministic_uuid(f"sch_nc_{comp.ref}_{pnum}")
                sch_ncs.append(f'  (no_connect (at {px:.2f} {py:.2f}) (uuid {nc_u}))')
            else:
                wu = deterministic_uuid(f"sch_wire_{comp.ref}_{pnum}")
                lu = deterministic_uuid(f"sch_lbl_{comp.ref}_{pnum}")
                sch_wires.append(
                    f'  (wire (pts (xy {px:.2f} {py:.2f}) (xy {wx:.2f} {py:.2f})) '
                    f'(stroke (width 0) (type default)) (uuid {wu}))'
                )
                sch_labels.append(
                    f'  (global_label "{net}" (shape bidirectional) (at {wx:.2f} {py:.2f} {l_rot}) '
                    f'(effects (font (size 1.0 1.0))) (uuid {lu}))'
                )

        inst_u = deterministic_uuid(f"sch_inst_{comp.ref}")
        sch_instances.append(
            f'  (symbol (lib_id "sEMG_Parts:{sk}") (at {sx:.2f} {sy:.2f} 0) (unit 1)\n'
            f'    (in_bom {"no" if comp.is_dnp else "yes"}) (on_board yes) (dnp {"yes" if comp.is_dnp else "no"})\n'
            f'    (uuid {inst_u})\n'
            f'    (property "Reference" "{comp.ref}" (at {sx:.2f} {sy - 6.35:.2f} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Value" "{comp.value}" (at {sx:.2f} {sy + 6.35:.2f} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Footprint" "sEMG_Footprints:{comp.fp_name}" (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) hide))\n'
            f'    (property "Datasheet" "" (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) hide))\n'
            f'    (property "LCSC" "{comp.lcsc}" (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) hide))\n'
            + "\n".join(pin_uuids)
            + "\n  )"
        )

    sch_lib_defs = [re.sub(r'^\s*\(symbol\s+"([^"]+)"', r'    (symbol "sEMG_Parts:\1"', sd, count=1) for sd in sym_defs]
    sch_text = (
        f'(kicad_sch (version 20230121) (generator emg_pcb_rev2)\n'
        f'  (uuid {deterministic_uuid("sch_root")})\n'
        f'  (paper "A3")\n'
        f'  (title_block\n'
        f'    (title "Wireless sEMG Biopotential Module Rev 2.0 (ESP32-C3 + AD8232)")\n'
        f'    (date "2026-11-28")\n'
        f'    (rev "2.0")\n'
        f'    (company "Real-Time CoP-JointAngle-EMG System")\n'
        f'  )\n'
        f'  (lib_symbols\n' + "\n".join(sch_lib_defs) + "\n  )\n"
        + "\n".join(sch_instances) + "\n"
        + "\n".join(sch_wires) + "\n"
        + "\n".join(sch_labels) + "\n"
        + "\n".join(sch_ncs) + "\n"
        + ")\n"
    )
    (KICAD_DIR / "sEMG_ESP32C3_AD8232.kicad_sch").write_text(sch_text, encoding="utf-8")


def instantiate_official_footprint(comp: Component, mod_text: str, net_map: Dict[str, int]) -> str:
    """Embed an official KiCad 10 .kicad_mod directly into .kicad_pcb with placement & net assignments."""
    kx = ORIGIN_X + comp.x
    ky = ORIGIN_Y + comp.y
    rot_str = f" {comp.rot:g}" if comp.rot else ""

    # Replace header `(footprint "<name>"` with qualified lib footprint + placement
    out = re.sub(
        r'^\(footprint\s+"[^"]+"',
        f'  (footprint "sEMG_Footprints:{comp.fp_name}"',
        mod_text.strip(),
        count=1,
    )
    # Remove file-only `(version ...)` / `(generator ...)` / `(generator_version ...)` inside embedded footprint
    out = re.sub(r'\n\s*\(version\s+[^)]+\)', '', out)
    out = re.sub(r'\n\s*\(generator\s+[^)]+\)', '', out)
    out = re.sub(r'\n\s*\(generator_version\s+[^)]+\)', '', out)
    out = re.sub(r'\n\s*\(embedded_fonts\s+[^)]+\)', '', out)

    # Inject `(uuid ...)` and `(at kx ky [rot])` right after `(layer "F.Cu")`
    fp_u = deterministic_uuid(f"pcb_fp_{comp.ref}")
    out = out.replace(
        '(layer "F.Cu")',
        f'(layer "F.Cu")\n\t(uuid "{fp_u}")\n\t(at {kx:.3f} {ky:.3f}{rot_str})',
        1,
    )

    # Update Reference and Value properties (and move Reference silkscreen to F.Fab to prevent silk_overlap/over_copper)
    out = re.sub(
        r'\(property\s+"Reference"\s+"[^"]*"',
        f'(property "Reference" "{comp.ref}"',
        out,
        count=1,
    )
    out = re.sub(
        r'\(property\s+"Value"\s+"[^"]*"',
        f'(property "Value" "{comp.value}"',
        out,
        count=1,
    )
    # Keep silkscreen super clean: move component silkscreen lines/text that risk pad overlap on dense parts?
    # Actually only move Reference text to F.Fab so official polarity marks stay visible on F.SilkS!
    out = re.sub(
        r'(\(property\s+"Reference"[^)]+\(at[^)]+\)\s*\(layer\s+)"F\.SilkS"',
        r'\1"F.Fab"',
        out,
        count=1,
    )
    # Remove any `(uuid ...)` inside sub-items to avoid duplicate UUIDs across multiple instances of same footprint
    out = re.sub(r'\s*\(uuid\s+"[^"]+"\)', '', out)
    # Re-insert unique footprint UUID
    out = out.replace(
        f'(at {kx:.3f} {ky:.3f}{rot_str})',
        f'(uuid "{fp_u}")\n\t(at {kx:.3f} {ky:.3f}{rot_str})',
        1,
    )

    # Inject `(net <id> "<name>")` into each electrical pad block
    pad_idx = 0

    def _inject_pad_net(match: re.Match) -> str:
        nonlocal pad_idx
        pad_idx += 1
        blk = match.group(0)
        m_hdr = re.match(r'\(pad\s+"([^"]*)"\s+(\S+)', blk)
        if not m_hdr:
            return blk
        pnum, ptype = m_hdr.group(1), m_hdr.group(2)
        if not pnum or ptype == "np_thru_hole":
            return blk
        net = comp.pin_nets.get(pnum, "")
        if not net:
            return blk
        nid = net_map[net]
        pu = deterministic_uuid(f"pad_{comp.ref}_{pnum}_{pad_idx}")
        return blk[:-1] + f'\n\t\t(net {nid} "{net}")\n\t\t(uuid "{pu}")\n\t)'

    # Parse and replace each `(pad ...)` block safely using balanced parentheses
    res = []
    i = 0
    n = len(out)
    while i < n:
        if out[i:i + 5] == "(pad ":
            depth = 0
            in_str = False
            esc = False
            j = i
            while j < n:
                ch = out[j]
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = not in_str
                elif not in_str:
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            break
                j += 1
            blk = out[i:j + 1]
            # In KiCad .kicad_pcb, pad rotation is absolute (footprint rot + local pad rot)
            if comp.rot != 0.0:
                def _rot_pad(m_at: re.Match) -> str:
                    lx_s, ly_s, pr_s = m_at.group(1), m_at.group(2), m_at.group(3)
                    new_ang = (float(pr_s or 0.0) + comp.rot) % 360.0
                    return f"(at {lx_s} {ly_s} {new_ang:g})"
                blk = re.sub(r'\(at\s+([-0-9.]+)\s+([-0-9.]+)(?:\s+([-0-9.]+))?\)', _rot_pad, blk, count=1)
            # Inject net directly
            m_hdr = re.match(r'\(pad\s+"([^"]*)"\s+(\S+)', blk)
            if m_hdr and m_hdr.group(1) and m_hdr.group(2) != "np_thru_hole":
                pnum = m_hdr.group(1)
                net = comp.pin_nets.get(pnum, "")
                if net:
                    pad_idx += 1
                    nid = net_map[net]
                    pu = deterministic_uuid(f"pad_{comp.ref}_{pnum}_{pad_idx}")
                    blk = blk[:-1] + f'\n\t\t(net {nid} "{net}")\n\t\t(uuid "{pu}")\n\t)'
            res.append(blk)
            i = j + 1
        else:
            res.append(out[i])
            i += 1
    return "".join(res)


def write_pcb(comps: List[Component], mods: Dict[str, str], segments, vias):
    nets = [""]
    for comp in comps:
        for net in comp.pin_nets.values():
            if net and net not in nets:
                nets.append(net)
    net_map = {name: idx for idx, name in enumerate(nets)}
    net_decls = "\n".join(f'  (net {idx} "{name}")' for idx, name in enumerate(nets))

    fp_blocks = [instantiate_official_footprint(comp, mods[comp.fp_name], net_map) for comp in comps]

    seg_lines = []
    for idx, (net, x1, y1, x2, y2, w, layer) in enumerate(segments):
        nid = net_map.get(net, 0)
        su = deterministic_uuid(f"seg_{idx}")
        seg_lines.append(
            f'  (segment (start {ORIGIN_X + x1:.3f} {ORIGIN_Y + y1:.3f}) '
            f'(end {ORIGIN_X + x2:.3f} {ORIGIN_Y + y2:.3f}) (width {w:.3f}) '
            f'(layer "{layer}") (net {nid}) (uuid "{su}"))'
        )

    via_lines = []
    for idx, (net, vx, vy, vsz, vdrl) in enumerate(vias):
        nid = net_map.get(net, 0)
        vu = deterministic_uuid(f"via_{idx}")
        via_lines.append(
            f'  (via (at {ORIGIN_X + vx:.3f} {ORIGIN_Y + vy:.3f}) (size {vsz:.3f}) (drill {vdrl:.3f}) '
            f'(layers "F.Cu" "B.Cu") (net {nid}) (uuid "{vu}"))'
        )

    gnd_id = net_map["GND"]
    x0, y0, x1, y1 = ORIGIN_X, ORIGIN_Y, ORIGIN_X + BOARD_W, ORIGIN_Y + BOARD_H
    pcb_text = f"""(kicad_pcb
  (version 20241229)
  (generator "emg_pcb_rev2")
  (generator_version "10.0")
  (general
    (thickness 1.6)
    (legacy_teardrops no)
  )
  (paper "A4")
  (layers
    (0 "F.Cu" signal)
    (2 "B.Cu" signal)
    (9 "F.Adhes" user "F.Adhesive")
    (11 "B.Adhes" user "B.Adhesive")
    (13 "F.Paste" user)
    (15 "B.Paste" user)
    (5 "F.SilkS" user "F.Silkscreen")
    (7 "B.SilkS" user "B.Silkscreen")
    (1 "F.Mask" user)
    (3 "B.Mask" user)
    (17 "Dwgs.User" user "User.Drawings")
    (19 "Cmts.User" user "User.Comments")
    (25 "Edge.Cuts" user)
    (27 "Margin" user)
    (29 "B.CrtYd" user "B.Courtyard")
    (31 "F.CrtYd" user "F.Courtyard")
    (33 "B.Fab" user)
    (35 "F.Fab" user)
  )
  (setup
    (pad_to_mask_clearance 0)
    (allow_soldermask_bridges_in_footprints no)
    (pcbplotparams
      (layerselection 0x00000000_00000000_55555555_5755f5ff)
      (plot_on_all_layers_selection 0x00000000_00000000_00000000_00000000)
      (disableapertmacros no)
      (usegerberextensions yes)
      (usegerberattributes yes)
      (usegerberadvancedattributes yes)
      (creategerberjobfile yes)
      (svgprecision 4)
      (excludeedgelayer yes)
      (plotframeref no)
      (mode 1)
      (useauxorigin no)
      (hpglpennumber 1)
      (hpglpenspeed 20)
      (hpglpendiameter 15.000000)
      (pdf_front_fp_property_popups yes)
      (pdf_back_fp_property_popups yes)
      (dxfpolygonmode yes)
      (dxfimperialunits yes)
      (dxfusepcbnewfont yes)
      (psnegative no)
      (psa4output no)
      (plot_black_and_white yes)
      (sketchpadsonfab no)
      (plotpadnumbers no)
      (hidednponfab no)
      (sketchdnponfab yes)
      (crossoutdnponfab yes)
      (subtractmaskfromsilk yes)
      (outputformat 1)
      (mirror no)
      (drillshape 0)
      (scaleselection 1)
      (outputdirectory "../production/gerbers/")
    )
  )
{net_decls}
  (gr_rect (start {x0:.3f} {y0:.3f}) (end {x1:.3f} {y1:.3f})
    (stroke (width 0.15) (type solid)) (fill no) (layer "Edge.Cuts") (uuid "{deterministic_uuid('edge_cuts')}")
  )
  (gr_text "sEMG Wireless Module Rev 2.0 | ESP32-C3 + AD8232" (at {x0 + 30.0:.2f} {y0 + 1.8:.2f}) (layer "F.SilkS")
    (effects (font (size 0.9 0.9) (thickness 0.15))) (uuid "{deterministic_uuid('silk_top_1')}")
  )
  (gr_text "+" (at {x0 + 12.0:.2f} {y0 + 38.0:.2f}) (layer "F.SilkS")
    (effects (font (size 1.1 1.1) (thickness 0.18))) (uuid "{deterministic_uuid('silk_j3_plus')}")
  )
  (gr_text "-" (at {x0 + 14.0:.2f} {y0 + 38.0:.2f}) (layer "F.SilkS")
    (effects (font (size 1.1 1.1) (thickness 0.18))) (uuid "{deterministic_uuid('silk_j3_minus')}")
  )
  (gr_text "WIRELESS sEMG ACQUISITION MODULE - REV 2.0" (at {x0 + 40.0:.2f} {y0 + 14.0:.2f}) (layer "B.SilkS")
    (effects (font (size 1.0 1.0) (thickness 0.16)) (justify mirror)) (uuid "{deterministic_uuid('silk_b1')}")
  )
  (gr_text "AD8232 (21.6-467 Hz, G=1013) + ESP32-C3 (1 kHz DSP + BLE 5.0)" (at {x0 + 40.0:.2f} {y0 + 18.0:.2f}) (layer "B.SilkS")
    (effects (font (size 0.8 0.8) (thickness 0.14)) (justify mirror)) (uuid "{deterministic_uuid('silk_b2')}")
  )
  (gr_text "Real-Time CoP-JointAngle-EMG System | github.com/OscarIHG" (at {x0 + 40.0:.2f} {y0 + 22.0:.2f}) (layer "B.SilkS")
    (effects (font (size 0.85 0.85) (thickness 0.14)) (justify mirror)) (uuid "{deterministic_uuid('silk_b3')}")
  )
  (gr_text "SAFETY: RUN ON 3.7V LIPO BATTERY ONLY WHEN ATTACHED TO SUBJECT" (at {x0 + 40.0:.2f} {y0 + 26.5:.2f}) (layer "B.SilkS")
    (effects (font (size 0.8 0.8) (thickness 0.14)) (justify mirror)) (uuid "{deterministic_uuid('silk_b4')}")
  )
{chr(10).join(fp_blocks)}
{chr(10).join(seg_lines)}
{chr(10).join(via_lines)}
  (zone (net {gnd_id}) (net_name "GND") (layer "B.Cu") (uuid "{deterministic_uuid('zone_gnd_b')}")
    (hatch edge 0.5)
    (connect_pads yes (clearance 0.20))
    (min_thickness 0.20)
    (fill yes (thermal_gap 0.20) (thermal_bridge_width 0.25))
    (polygon
      (pts
        (xy {x0 + 0.4:.3f} {y0 + 0.4:.3f})
        (xy {x0 + 70.0:.3f} {y0 + 0.4:.3f})
        (xy {x0 + 70.0:.3f} {y1 - 0.4:.3f})
        (xy {x0 + 0.4:.3f} {y1 - 0.4:.3f})
      )
    )
  )
  (zone (net {gnd_id}) (net_name "GND") (layer "F.Cu") (uuid "{deterministic_uuid('zone_gnd_f')}")
    (hatch edge 0.5)
    (connect_pads yes (clearance 0.20))
    (min_thickness 0.20)
    (fill yes (thermal_gap 0.20) (thermal_bridge_width 0.25))
    (polygon
      (pts
        (xy {x0 + 0.4:.3f} {y0 + 0.4:.3f})
        (xy {x0 + 70.0:.3f} {y0 + 0.4:.3f})
        (xy {x0 + 70.0:.3f} {y1 - 0.4:.3f})
        (xy {x0 + 0.4:.3f} {y1 - 0.4:.3f})
      )
    )
  )
)
"""
    (KICAD_DIR / "sEMG_ESP32C3_AD8232.kicad_pcb").write_text(pcb_text, encoding="utf-8")


# ------------------------------------------------------------------------------
# JLCPCB Production Export (Single Authoritative BOM + CPL + Gerbers + Renders)
# ------------------------------------------------------------------------------
def write_jlcpcb_bom(comps: List[Component]):
    grouped: Dict[Tuple[str, str, str, str, str, str], List[str]] = defaultdict(list)
    for comp in comps:
        if comp.is_dnp:
            continue
        key = (comp.value, comp.fp_name, comp.lcsc, comp.mpn, comp.manufacturer, comp.jlc_tier)
        grouped[key].append(comp.ref)

    bom_path = PROD_DIR / "JLCPCB_BOM.csv"
    with bom_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Comment", "Designator", "Footprint", "JLCPCB Part #", "MPN", "Manufacturer", "JLCPCB Tier", "Qty"])
        for (val, fp, lcsc, mpn, mfr, tier), refs in grouped.items():
            w.writerow([val, ",".join(refs), fp, lcsc, mpn, mfr, tier, len(refs)])


def write_jlcpcb_cpl(comps: List[Component], pos_csv: Path):
    comp_map = {c.ref: c for c in comps}
    with pos_csv.open("r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    cpl_path = PROD_DIR / "JLCPCB_CPL.csv"
    with cpl_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Val", "Package", "Mid X", "Mid Y", "Rotation", "Layer"])
        for r in rows:
            ref = r["Ref"]
            comp = comp_map.get(ref)
            if comp is None or comp.is_dnp or comp.is_tht:
                continue
            rot = (float(r["Rot"]) + comp.jlc_rot_offset) % 360.0
            w.writerow([ref, comp.value, comp.fp_name, r["PosX"], r["PosY"], f"{rot:.1f}", r["Side"]])


def run_kicad_cli(cli: Path, comps: List[Component], render_3d: bool = True):
    sch = str(KICAD_DIR / "sEMG_ESP32C3_AD8232.kicad_sch")
    pcb = str(KICAD_DIR / "sEMG_ESP32C3_AD8232.kicad_pcb")

    # 1. Native ERC
    erc_out = PROD_DIR / "kicad_native_erc.json"
    subprocess.run([str(cli), "sch", "erc", "--format", "json", "-o", str(erc_out), sch], check=True)

    # 2. Native DRC + Zone Refill + Save Board
    drc_out = PROD_DIR / "kicad_native_drc.json"
    subprocess.run(
        [str(cli), "pcb", "drc", "--refill-zones", "--save-board", "--format", "json", "-o", str(drc_out), pcb],
        check=True,
    )

    # 3. Gerbers + Excellon Drill + POS
    for old_f in GERBER_DIR.glob("*"):
        if old_f.is_file():
            old_f.unlink()
    subprocess.run([
        str(cli), "pcb", "export", "gerbers",
        "--layers", "F.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts",
        "--check-zones",
        "-o", str(GERBER_DIR) + os.sep,
        pcb,
    ], check=True)
    subprocess.run([
        str(cli), "pcb", "export", "drill",
        "--format", "excellon",
        "--excellon-separate-th",
        "--generate-map",
        "--map-format", "gerberx2",
        "-o", str(GERBER_DIR) + os.sep,
        pcb,
    ], check=True)
    pos_csv = PROD_DIR / "kicad_native_pos.csv"
    subprocess.run([
        str(cli), "pcb", "export", "pos",
        "--format", "csv",
        "--units", "mm",
        "--use-drill-file-origin",
        "-o", str(pos_csv),
        pcb,
    ], check=True)
    write_jlcpcb_cpl(comps, pos_csv)

    # Zip Gerbers + Drill for JLCPCB upload
    zip_path = PROD_DIR / "sEMG_ESP32C3_AD8232_Gerbers.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for gf in sorted(GERBER_DIR.iterdir()):
            if gf.is_file():
                zf.write(gf, arcname=gf.name)

    # 4. Native KiCad 2D SVGs & 3D Raytraced PNGs
    subprocess.run([str(cli), "sch", "export", "svg", "-o", str(IMG_DIR), sch], check=True)
    subprocess.run([
        str(cli), "pcb", "export", "svg",
        "--layers", "F.Cu,B.Cu,F.SilkS,F.Mask,Edge.Cuts",
        "--page-size-mode", "2",
        "-o", str(IMG_DIR / "pcb_2d.svg"),
        pcb,
    ], check=True)
    if render_3d:
        subprocess.run([
            str(cli), "pcb", "render",
            "--side", "top", "--quality", "high", "--width", "1600", "--height", "1000",
            "--background", "opaque",
            "-o", str(IMG_DIR / "pcb_3d_top.png"),
            pcb,
        ], check=True)
        subprocess.run([
            str(cli), "pcb", "render",
            "--side", "top", "--rotate", "-32,0,28", "--quality", "high", "--width", "1600", "--height", "1000",
            "--background", "opaque",
            "-o", str(IMG_DIR / "pcb_3d_iso.png"),
            pcb,
        ], check=True)

    # Report summary
    erc = json.loads(erc_out.read_text(encoding="utf-8"))
    drc = json.loads(drc_out.read_text(encoding="utf-8"))
    erc_v = sum(len(s.get("violations", [])) for s in erc.get("sheets", []))
    drc_err = [v for v in drc.get("violations", []) if v.get("severity") == "error"]
    drc_warn = [v for v in drc.get("violations", []) if v.get("severity") == "warning"]
    unconn = drc.get("unconnected_items", [])
    print(f"[KiCad 10 CLI] ERC violations={erc_v} | DRC errors={len(drc_err)}, warnings={len(drc_warn)}, unconnected={len(unconn)}")
    for v in drc_err[:15]:
        print("  DRC ERROR:", v.get("type"), "-", v.get("description"))
    for v in drc_warn[:15]:
        print("  DRC WARN :", v.get("type"), "-", v.get("description"))
    for u in unconn[:15]:
        print("  UNCONN   :", u.get("description"))


def main():
    import sys
    render_3d = "--skip-render" not in sys.argv
    cli, fp_root = find_kicad_install()
    print(f"[Build] KiCad CLI={cli}, Official Footprints={fp_root}")
    mods = sync_official_footprints(fp_root)
    comps = build_components()
    wpads = collect_world_pads(comps, mods)
    segments, vias, unrouted = route_board(comps, wpads)
    write_kicad_tables_and_project()
    write_schematic_and_symbols(comps)
    write_pcb(comps, mods, segments, vias)
    write_jlcpcb_bom(comps)
    if cli is not None:
        run_kicad_cli(cli, comps, render_3d=render_3d)
    else:
        print("[Build] kicad-cli not found; generated KiCad files & BOM without CLI export.")


if __name__ == "__main__":
    main()
