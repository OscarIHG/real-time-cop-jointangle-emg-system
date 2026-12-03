# PCB del módulo sEMG inalámbrico — Rev 2.0 (`ESP32-C3` + `AD8232`)

Diseño de producción en **KiCad 10** de la placa sEMG portátil del sistema *Real-Time CoP-JointAngle-EMG*, optimizada para **JLCPCB PCBA Económico** (2 capas, $78\times 48\text{ mm}$, pasivos 100 % *Basic*, huellas oficiales IPC-7351 de KiCad 10, `0` errores ERC, `0` errores DRC y `0` redes sin conectar).

> **Aviso de seguridad eléctrica.** Este dispositivo se conecta a una persona mediante electrodos superficiales. Debe funcionar **exclusivamente con batería LiPo 1S** y **nunca** estar conectado al cable USB-C ni a la red eléctrica mientras los electrodos están puestos. No es un dispositivo médico.

---

## Vistas 3D Raytraced en KiCad 10 ($78 \times 48\text{ mm}$, 2 capas)

![Render 3D Superior — PCB sEMG Rev 2.0](docs/images/pcb_3d_top.png)

![Render 3D Isométrico — PCB sEMG Rev 2.0](docs/images/pcb_3d_iso.png)

---

## Estructura de `hardware/emg_pcb/`

| Ruta | Contenido |
|---|---|
| [`kicad/sEMG_ESP32C3_AD8232.kicad_pro`](kicad/sEMG_ESP32C3_AD8232.kicad_pro) | Proyecto KiCad 10 (reglas JLCPCB 2 capas: claro $0.15\text{ mm}$, pista $0.20\text{ mm}$, vías $0.50/0.30\text{ mm}$) |
| [`kicad/sEMG_ESP32C3_AD8232.kicad_sch`](kicad/sEMG_ESP32C3_AD8232.kicad_sch) | Esquemático nativo KiCad 10 (`0` violaciones ERC) |
| [`kicad/sEMG_ESP32C3_AD8232.kicad_pcb`](kicad/sEMG_ESP32C3_AD8232.kicad_pcb) | PCB ruteada de 2 capas con planos `GND` y keepout de antena (`0` errores DRC, `0` desconectados) |
| [`kicad/libs/`](kicad/libs/) | Símbolos y **16 huellas oficiales IPC-7351 de KiCad 10** (proyecto 100 % autocontenido) |
| [`production/sEMG_ESP32C3_AD8232_Gerbers.zip`](production/sEMG_ESP32C3_AD8232_Gerbers.zip) | Paquete Gerber RS-274X + Excellon Drill + `.gbrjob` listo para subir a JLCPCB |
| [`production/JLCPCB_BOM.csv`](production/JLCPCB_BOM.csv) | Lista de materiales unificada con números LCSC/MPN verificados para JLCPCB PCBA Económico |
| [`production/JLCPCB_CPL.csv`](production/JLCPCB_CPL.csv) | Archivo Pick-and-Place SMT generado directamente desde `kicad-cli pcb export pos` |
| [`production/kicad_native_erc.json`](production/kicad_native_erc.json) / [`kicad_native_drc.json`](production/kicad_native_drc.json) | Reportes nativos de verificación ERC y DRC de KiCad 10.0.6 |
| [`simulations/`](simulations/) | Netlist SPICE [`sEMG_AD8232_Rev2.cir`](simulations/sEMG_AD8232_Rev2.cir), simulador acoplado [`run_simulations.py`](simulations/run_simulations.py) y [`simulation_results.json`](simulations/simulation_results.json) |
| [`scripts/build_pcb.py`](scripts/build_pcb.py) / [`scripts/verify_pcb.py`](scripts/verify_pcb.py) | Generador determinista KiCad 10 + suite de verificación automática |
| [`docs/test_plan_and_validation.md`](docs/test_plan_and_validation.md) | Protocolo de validación paso a paso (Pruebas 1 a 8) |
| [`../3d_prints/emg_enclosure/`](../3d_prints/emg_enclosure/README.md) | Carcasa 3D imprimible (`emg-enclosure-bottom.stl`, `emg-enclosure-top.stl`, `.scad`) |
| [`../../esp32_firmware/esp32_firmware.ino`](../../esp32_firmware/esp32_firmware.ino) | Firmware único de producción (timer hardware `esp_timer` a 1 kHz + DSP + BLE 5.0 NUS) |

---

## 1. Coherencia con el Paper y Optimizaciones de Rev 2.0

El paper publicado (CNIB 2025, Sec. 3.2) describe un módulo sEMG basado en "AD8832" (errata tipográfica del chip **AD8232** de Analog Devices) con preamplificación, rectificación, suavizado, digitalización con ESP32, enlace Bluetooth a ~100 Hz y dos baterías de 9 V (±9 V).

La **Rev 2.0** cumple funcionalmente cada requisito del paper y mejora costo, precisión y confiabilidad:

1. **Front-end analógico `AD8232ACPZ-R7` exacto según datasheet Rev. D (Figs. 50, 55 y 60):**
   - Preamplificación diferencial $G_{\text{IA}} = 100$ + rechazo de modo común `RLD` + recuperación rápida (`FR = +3V3A`, `SW = HP_OUT`) + detección DC de electrodo suelto (`R3, R4 = 10 MΩ` a `+3V3A`, `LOD+`/`LOD−` a `GPIO5`/`GPIO6`).
   - Pasabanda real acoplado **$21.6\text{ – }466.7\text{ Hz}$** con ganancia **$G = 1013\text{ V/V}$ ($60.11\text{ dB}$)**, **$0.001\text{ dB}$ de peaking** y **$+71\,\%$ de margen de estabilidad** ante tolerancias de ±20 %, usando exclusivamente pasivos **JLCPCB Basic ($0 tarifa)**.
2. **Escalado exacto al rango lineal del ADC del `ESP32-C3` (`0–2.5 V`):**
   - El ADC1 del `ESP32-C3` (`ADC_11db`) es lineal hasta $2.5\text{ V}$ (no $3.3\text{ V}$). El divisor `R23 = 10 kΩ` / `R29 = 22 kΩ` + `C13 = 10 nF` ($k = 22/32 = 0.6875$, $f_c = 2.31\text{ kHz}$) mapea toda la excursión $0\text{–}3.3\text{ V}$ del `AD8232` a **$0\text{–}2.27\text{ V}$** (centrado en $1.13\text{ V}$), eliminando el recorte asimétrico; el firmware multiplica por $32/22$ antes del DSP.
3. **DSP determinista en el `ESP32-C3` a $1000\text{ Hz}$ (`esp_timer`) → $100\text{ Hz}$ BLE 5.0:**
   - Elimina 2 op-amps externos, diodos de rectificación y el chip puente `CH340C` (ahorro significativo de costo BOM y montaje SMT).
   - Aplica **notch digital de 60 Hz ($Q = 15$) a $1000\text{ Hz}$ antes de rectificar**, rectificación de onda completa sin zona muerta ($1.8 \times |v_{\text{ac}}|$), **filtro Butterworth de 4.º orden a $10\text{ Hz}$** (**$-56.19\text{ dB}$ en Nyquist $50\text{ Hz}$**, $-62.66\text{ dB}$ en $60\text{ Hz}$) y diezmado $10:1$ a **$100\text{ Hz}$**.
   - Envía paquetes agrupados de 4 muestras por notificación BLE (`25 notificaciones/s`) por **Nordic UART Service (NUS)** como `ESP32Roquiva` — funciona sin emparejamiento manual ni puertos COM en Windows, Raspberry Pi (Linux) y macOS vía `bleak`.
4. **Alimentación LiPo 1S segura y flasheable por USB-C sin batería:**
   - Cargador `TP4054-42-SOT25R` (`C32574`, *Promotional* $0 tarifa, $500\text{ mA}$) + **power-path / load-sharing** con `AO3401A` (`C15127`, *Basic*) y `B5819W` (`C8598`, *Basic*).
   - Regulador LDO de **$600\text{ mA}$ y bajo ruido** `AP2112K-3.3TRG1` (`C51118`, compatible pin-a-pin con `ME6211C33M5G-N` `C82942`) que soporta sin *brownout* los picos RF de ~335 mA del `ESP32-C3`.
   - Interruptor deslizable `SW1` (`MSK12C02`) conectado al pin `EN` del LDO ($< 1\ \mu\text{A}$ de corriente, cero caída de tensión en la ruta de potencia).
   - Pines de strapping del `ESP32-C3` respetados al 100 % (`GPIO2` y `GPIO8` con pull-up de `10 kΩ`, `GPIO9` con `10 kΩ` + `SW3`, LED de estado movido a `GPIO10` sin strapping, y pines no usados `11, 12, 17, 18` dejados en circuito abierto).

---

## 2. Diagrama de Bloques

```text
 Electrodos ─ Jack 3.5 mm ─► ESD BAV99 ─► AD8232 (U1) ──────────► Divisor ADC ──► ESP32-C3-WROOM-02 (U4)
 (RA, LA, RL)   (J1)         R1,R2=10k    In-Amp G=100            R23=10k/R29=22k GPIO4 (ADC1_CH4 @ 1 kHz)
                             R3,R4=10M    HPF 2p (21.6 Hz,Fig.55) C13=10nF        ├─► Notch 60 Hz (Q=15)
                             a +3V3A      LPF SK (467 Hz, Fig.60) (0–2.27 V)      ├─► Rectif. digital (×1.8)
                                          G_tot=1013 (60.1 dB)                    ├─► Butterworth 4.º (10 Hz)
                                          RLD → R13(330k) → RL                    └─► Diezmado 100 Hz (BLE 5.0)
                                          LO+/LO- ───────────────────────────────► GPIO5 / GPIO6
                                          SDN ◄─────────────────────────────────── GPIO7 (pull-up R24=100k)
                                          LED estado ────────────────────────────► GPIO10 (R38=1k + D4)
                                                                                     ▲
 LiPo 1S ─► TP4054 (U6) ─► Power-Path (Q1 AO3401A + D5 B5819W) ─► AP2112K-3.3 (U5)  │ USB-C Nativo (J2)
 3.7 V      (500 mA)        ▲                  │ SW1 → U5_EN       600 mA LDO        └──► GPIO18 / GPIO19
                            └── USB-C 5 V ─────┘                   ├─► +3V3 (ESP32)
                                                                   └─► FB1 → +3V3A (AD8232)
```

---

## 3. Bloques del Circuito y Valores Finales Verificados

### 3.1 Entrada de electrodos y protección
- **`J1` (`SJ1-3523N`, `C20182914`, THT):** Tip (`T`) = `RA`, Ring (`R`) = `LA`, Sleeve (`S`) = `RL`.
- **`D1`, `D2` (`BAV99`, `C2500` Basic):** sujeción ESD entre `GND` y `+3V3A`.
- **`R1`, `R2` (`10 kΩ`, `C25804` Basic):** limitación de corriente de seguridad en serie.
- **`R3`, `R4` (`10 MΩ`, `C7250` Basic):** pull-up hacia `+3V3A` para detección DC de electrodo suelto (AD8232 Fig. 50).

### 3.2 Front-end `AD8232ACPZ-R7` (`U1`, `C43216`)
| Etapa | Componentes (todos JLCPCB Basic) | Resultado simulado |
|---|---|---|
| HPF Polo 1 (lazo IA, Fig. 55) | `R5 = 10 MΩ` (`IAOUT`↔`HPSENSE`), `C1 = 100 nF` (`HPSENSE`↔`HPDRIVE`) | $f_{c1} = \frac{100}{2\pi R_5 C_1} = 15.92\text{ Hz}$ |
| HPF Polo 2 + Fast Restore | `C2 = 100 nF` (`IAOUT`↔`HP_OUT`), `R6 = 120 kΩ` (`HP_OUT`↔`VREF`), `SW`=`HP_OUT`, `FR`=`+3V3A` | $f_{c2} = 13.26\text{ Hz}$ → **$f_{-3\text{dB,low}} = 21.63\text{ Hz}$** |
| LPF Sallen-Key + G=10 (Fig. 60) | `R7 = 9.1 kΩ`, `R8 = 120 kΩ`, `C3 = 3.3 nF`, `C4 = 1.0 nF` (`OUT`↔`LP_MID`), `R9 = 9.1 kΩ`, `R10 = 82 kΩ` | **$G = 1013\text{ V/V}$ ($60.11\text{ dB}$)**, **$f_{-3\text{dB,high}} = 466.7\text{ Hz}$** (en ADC) |
| Referencia `VREF` | `R11 = R12 = 100 kΩ`, `C5 = 100 nF` | **$V_{\text{REF}} = 1.650\text{ V}$**, estabilización en $25\text{ ms}$ |
| Right-Leg Drive (`RLD`) | `C6 = 1.0 nF`, `R13 = 330 kΩ` | Rechazo de modo común de 60 Hz |
| Escalado ADC `ESP32-C3` | `R23 = 10 kΩ`, `R29 = 22 kΩ`, `C13 = 10 nF` | $0\text{–}3.3\text{ V} \rightarrow \mathbf{0\text{–}2.269\text{ V}}$, $f_c = 2.31\text{ kHz}$ |

![Respuesta en Frecuencia AD8232 + Escalador ADC](docs/images/bode_ad8232_bandpass.png)

![Respuesta DSP 1 kHz en ESP32-C3](docs/images/bode_dsp_1khz.png)

![Simulación Transitoria Completa Rev 2.0](docs/images/transient_chain_rev2.png)

### 3.3 Mapa de Pines del `ESP32-C3-WROOM-02-N4` (`U4`)
| Pin | GPIO | Red | Función |
|---|---|---|---|
| 1 | `3V3` | `+3V3` | Alimentación digital 3.3 V (`C28 = 22 µF`, `C29 = 100 nF`) |
| 2 | `EN` | `ESP_EN` | Reset (`R36 = 10 kΩ`, `C27 = 1 µF`, `SW2`) |
| 3 | `GPIO4` | `ADC_EMG` | Entrada sEMG escalada (`ADC1_CH4`, `EMG_PIN = 4`) |
| 4 | `GPIO5` | `LO_P` | `LOD+` del AD8232 (`LO_PLUS_PIN = 5`) |
| 5 | `GPIO6` | `LO_N` | `LOD−` del AD8232 (`LO_MINUS_PIN = 6`) |
| 6 | `GPIO7` | `AD8232_SDN` | Shutdown `SDN` del AD8232 (`SDN_PIN = 7`, pull-up `R24 = 100 kΩ`) |
| 7 | `GPIO8` | `ESP_IO8` | Strapping pull-up `R39 = 10 kΩ` a `+3V3` |
| 8 | `GPIO9` | `ESP_BOOT` | Strapping / botón descarga `SW3` + pull-up `R37 = 10 kΩ` |
| 9, 19 | `GND` | `GND` | Tierra y pad térmico con vías $0.30\text{ mm}$ |
| 10 | `GPIO10` | `LED_DRV` | LED de estado blanco `D4` + `R38 = 1 kΩ` (**sin strapping**, `LED_PIN = 10`) |
| 11, 12, 17, 18 | `IO20/21/1/0` | `NC` | Sin conectar (marcados `no_connect` en esquemático) |
| 13 / 14 | `GPIO18` / `19` | `USB_DN` / `USB_DP` | USB-Serial/JTAG nativo directo a USB-C `J2` (reversible `A6/B6`, `A7/B7`) |
| 15 | `GPIO3` | `VBAT_ADC` | Divisor batería `330 kΩ / 330 kΩ` + `100 nF` (`ADC1_CH3`, `VBAT_PIN = 3`) |
| 16 | `GPIO2` | `ESP_IO2` | Strapping obligatorio HIGH: pull-up `R40 = 10 kΩ` a `+3V3` |

---

## 4. Fabricación Económica en JLCPCB

1. Sube [`production/sEMG_ESP32C3_AD8232_Gerbers.zip`](production/sEMG_ESP32C3_AD8232_Gerbers.zip) a JLCPCB (**2 capas, FR-4 1.6 mm, 1 oz, $78\times 48\text{ mm}$** — tarifa económica `$2`).
2. Activa **PCB Assembly → Economic PCBA (Top Side)** y sube [`production/JLCPCB_BOM.csv`](production/JLCPCB_BOM.csv) y [`production/JLCPCB_CPL.csv`](production/JLCPCB_CPL.csv).
3. Todos los pasivos, LEDs, `BAV99`, `AO3401A`, `B5819W`, `FB1`, `SW2/SW3` son **Basic ($0 tarifa)** y `TP4054` es **Promotional ($0 tarifa)**. Los únicos componentes THT (`J1` jack 3.5 mm y `J3` JST-PH) se pueden soldar a mano para ahorrar cargos THT.
4. Verifica siempre la vista previa 3D de JLCPCB antes de confirmar el pedido (especialmente rotaciones de `U1`, `U4`, `U5`, `U6`, `D1`, `D2`, `D5`, `Q1`, `J2`, `SW1`).

### Regeneración y Verificación Automática

```bash
python hardware/emg_pcb/simulations/run_simulations.py
python hardware/emg_pcb/scripts/build_pcb.py
python hardware/emg_pcb/scripts/verify_pcb.py
```
