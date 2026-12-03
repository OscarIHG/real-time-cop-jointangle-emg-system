# Plan de Pruebas y Validación — PCB Módulo sEMG Rev 2.0

Protocolo de validación eléctrica, inalámbrica y fisiológica para la placa **sEMG Rev 2.0 (`ESP32-C3-WROOM-02-N4` + `AD8232ACPZ-R7`)**, alineado con el código en `acquisition_systems/`, el firmware `esp32_firmware/esp32_firmware.ino` y el paper CNIB 2025.

> **Aviso de Seguridad Eléctrica.** **Nunca** conectes electrodos a una persona durante las Pruebas 1 a 6 ni mientras el cable USB-C esté enchufado. Las Pruebas 7 y 8 (electrodos sobre piel) deben ejecutarse **exclusivamente con la batería LiPo 1S de 3.7 V** y el cable USB-C físicamente desconectado.

---

## 1. Resumen de Verificación en Simulación y KiCad 10

### 1.1 Respuesta Analógica y DSP 1 kHz ([`simulations/simulation_results.json`](../simulations/simulation_results.json))

| Parámetro | Requisito | Resultado Rev 2.0 | Estado |
|---|---|---|---|
| Ganancia en banda media (`AD8232`) | $\approx 1000\text{ V/V}$ ($60\text{ dB}$) | **$1013.1\text{ V/V}$ ($60.11\text{ dB}$)**, peaking $0.001\text{ dB}$ | **CUMPLE** |
| Corte inferior HPF ($-3\text{ dB}$, Fig. 55) | $\approx 20\text{ Hz}$ | **$21.63\text{ Hz}$** (`R5=10M, C1=C2=100n, R6=120k`) | **CUMPLE** |
| Corte superior LPF en ADC ($-3\text{ dB}$, Fig. 60) | $\approx 450\text{ Hz}$ | **$466.7\text{ Hz}$** (margen de estabilidad $+71\,\%$) | **CUMPLE** |
| Rango de voltaje en `GPIO4` (`ESP32-C3`) | $< 2.50\text{ V}$ (límite lineal ADC1) | **$0\text{–}2.269\text{ V}$** (`R23=10k / R29=22k`, $k=0.6875$) | **CUMPLE** |
| Atenuación anti-aliasing en Nyquist ($50\text{ Hz}$) | $\le -40\text{ dB}$ | **$-56.19\text{ dB}$** (Butterworth 4.º orden @ $1000\text{ Hz}$) | **CUMPLE** |
| Atenuación en $60\text{ Hz}$ (LPF + notch previo) | Alta supresión de red eléctrica | **$-62.66\text{ dB}$** (LPF) + notch digital $Q=15$ previo | **CUMPLE** |
| Ruido en reposo referido a salida | $< 10\text{ mV}_{\text{pp}}$ | **$0.128\text{ mV}_{\text{pp}}$** | **CUMPLE** |

### 1.2 Verificación Nativa en KiCad 10.0.6 (`kicad-cli`)

| Revisión | Resultado |
|---|---|
| Esquemático ERC (`production/kicad_native_erc.json`) | **`0` violaciones** |
| PCB DRC (`production/kicad_native_drc.json`) | **`0` errores, `0` objetos no conectados** |
| Huellas físicas | **16/16 huellas oficiales IPC-7351 de KiCad 10** |
| Keepout de antena `ESP32-C3` | Zona libre de cobre en `F.Cu` y `B.Cu` (`X = 70.5–78.0 mm`) |

---

## 2. Protocolo de Pruebas (1 a 8)

### Prueba 1: Alimentación, Power-Path y Referencia (`VREF`)
1. Sin electrodos y sin USB-C, conecta una batería LiPo 1S ($3.7\text{–}4.2\text{ V}$) en `J3` y desliza `SW1` a **ON**.
2. Mide respecto a `TP7` (`GND`):
   - `TP6` (`VBAT_RAW`): voltaje de la celda ($3.7\text{–}4.2\text{ V}$).
   - `TP5` (`VSYS`): $\approx V_{\text{BAT}}$ (caída $< 20\text{ mV}$ en `Q1` `AO3401A`).
   - `TP4` (`+3V3`): **$3.30\text{ V} \pm 3\,\%$** ($3.20\text{–}3.40\text{ V}$, salida del `AP2112K-3.3TRG1`).
   - `TP1` (`VREF`): **$1.65\text{ V} \pm 2\,\%$** ($1.62\text{–}1.68\text{ V}$, habilitado automáticamente por `R24` antes de programar el MCU).
3. Desliza `SW1` a **OFF**: `TP4 (+3V3)` cae a $0\text{ V}$ y el consumo de reposo en batería es $< 10\ \mu\text{A}$.

### Prueba 2: Carga USB-C y Flasheo por USB Nativo (sin batería o con batería)
1. Con electrodos **desconectados** de `J1` y `SW1` en **ON**, conecta la PCB por USB-C a la computadora o Raspberry Pi.
2. Verifica que:
   - El power-path (`D5` `B5819W` + `Q1` `AO3401A`) alimenta `TP5 (VSYS) ≈ 4.6 V` y `TP4 (+3V3) = 3.30 V` incluso sin batería.
   - Con batería conectada, el LED rojo `D3` enciende indicando carga (`TP4054`, $500\text{ mA}$).
   - El sistema detecta el puerto USB-Serial/JTAG nativo (`/dev/ttyACM0` en Linux o `COMx` en Windows).
3. Compila y flashea `esp32_firmware/esp32_firmware.ino`:
   ```bash
   arduino-cli compile --fqbn esp32:esp32:esp32c3:CDCOnBoot=cdc esp32_firmware
   arduino-cli upload  --fqbn esp32:esp32:esp32c3:CDCOnBoot=cdc -p /dev/ttyACM0 esp32_firmware
   ```
   *(Si la placa está virgen y no entra automáticamente a descarga, mantén presionado `SW3 (BOOT)` mientras pulsas y sueltas `SW2 (EN)`.)*
4. **Criterio:** El LED blanco `D4` (`GPIO10`) parpadea a $1\text{ Hz}$ y el monitor serie imprime `BLE 5.0 NUS READY (ESP32Roquiva)`. Enviando `'B'` por serie devuelve `VBAT:x.xxx`.

### Prueba 3: Respuesta en Frecuencia del Front-End AD8232 ($20\text{–}450\text{ Hz}$)
1. Inyecta una senoide diferencial limpia de $1.0\text{ mV}_{\text{p}}$ ($2.0\text{ mV}_{\text{pp}}$) entre Tip (`RA`) y Ring (`LA`) referenciada a Sleeve (`RL`) usando un atenuador pasivo $1000:1$ ($100\text{ k}\Omega$ / $100\ \Omega$).
2. Activa la adquisición enviando `'1'` (para poner `SDN = HIGH`) y observa `TP2` (`AD8232_OUT`) y `TP3` (`ADC_EMG`) en osciloscopio.
3. **Criterio:**
   - En $100\text{ Hz}$: `TP2` muestra $\approx 1.0\text{ V}_{\text{p}}$ centrado en $1.65\text{ V}$ ($G \approx 1000$), y `TP3` muestra $\approx 0.69\text{ V}_{\text{p}}$ centrado en $1.13\text{ V}$ (siempre $< 2.3\text{ V}$).
   - Puntos de $-3\text{ dB}$ en `TP3`: corte inferior $21.6\text{ Hz} \pm 3\text{ Hz}$ y corte superior $467\text{ Hz} \pm 35\text{ Hz}$.

### Prueba 4: Detección de Envolvente, Notch 60 Hz y Anti-Aliasing ($-56\text{ dB}$ en $50\text{ Hz}$)
1. **Envolvente AM:** inyecta portadora de $85\text{ Hz}$ ($1.0\text{ mV}_{\text{p}}$) modulada al $100\,\%$ por una senoide de $2\text{ Hz}$. Verifica que el flujo a $100\text{ Hz}$ sigue suavemente la envolvente de $2\text{ Hz}$ dentro de $0\text{–}3.3\text{ V}$.
2. **Rechazo de 60 Hz:** inyecta un tono puro de $60\text{ Hz}$ ($0.2\text{ mV}_{\text{p}}$). El notch digital previo a la rectificación atenúa el tono antes de que genere offset DC en la envolvente.

### Prueba 5: Ruido en Reposo con Entradas en Corto
1. Inserta un plug TRS $3.5\text{ mm}$ con Tip, Ring y Sleeve puenteados en `J1`, alimentando solo por batería (`USB-C` desconectado).
2. Registra $10\text{ s}$ por BLE (`python scripts/hw_benchmark.py emg --source ble`).
3. **Criterio:** ruido pico a pico $< 10\text{ mV}_{\text{pp}}$ (cuantización ADC + ruido térmico).

### Prueba 6: Enlace Inalámbrico BLE 5.0 y Detección de Electrodo Suelto (`NaN`)
1. Sin emparejar manualmente en el sistema operativo, ejecuta:
   ```bash
   python -m acquisition_systems.doctor
   python scripts/hw_benchmark.py emg --source ble --seconds 15
   ```
2. **Criterio:**
   - `doctor` detecta `ESP32Roquiva` por BLE.
   - Tasa sostenida **$100.0\text{ Hz} \pm 1\text{ Hz}$**, **`0` `parse_errors`**.
   - Al desconectar `RA` o `LA`, `LOD+`/`LOD−` sube a HIGH, el firmware envía `NaN\r\n`, `EMGWorker` incrementa `leads_off_samples` (sin error de parseo ni desfase de reloj) y la GUI muestra **`[LEADS-OFF]`**.

### Prueba 7: Señal Fisiológica Real (Recto Abdominal — Paper Sec. 3.5)
1. **Confirma que el cable USB-C está desconectado** y la placa corre solo con batería LiPo 1S.
2. Limpia la piel con alcohol y coloca dos electrodos $\text{Ag/AgCl}$ sobre el **recto abdominal** (~$3\text{ cm}$ lateral al ombligo, separación $2\text{–}3\text{ cm}$) y el electrodo de referencia (`RL`) sobre la cresta ilíaca anterior superior.
3. Registra $10\text{ s}$ en reposo seguidos de 3 contracciones abdominales voluntarias de $3\text{ s}$.
4. **Criterio:** tono basal estable y bajo en reposo; ráfagas claras y repetibles durante contracción; aviso inmediato de `[LEADS-OFF]` si se despega un electrodo.

### Prueba 8: Sistema Multimodal Completo (Plataforma + Cámara USB + sEMG PCB)
1. Sujeto descalzo sobre la plataforma de fuerza (pies al ancho de los hombros); cámara USB **HBVCAM-W202012HD** a $2\text{ m}$ de distancia y $1\text{ m}$ de altura frontal.
2. Ejecuta la aplicación (`python -m acquisition_systems.app_gui`) con `emg_source: ble` (o `auto`) en `config.yaml` y realiza una grabación de $20\text{ s}$.
3. **Criterio:**
   - Los 4 paneles en vivo actualizan simultáneamente: sEMG ($100\text{ Hz}$), CoP ($125\text{ Hz}$), Body-Tracking y oblicuidad pélvica ($7\text{–}10\text{ fps}$ en RPi 4).
   - Al guardar se generan `<name>.csv`, `<name>_emg.csv`, `<name>_cop.csv`, `<name>_pose.csv`, `<name>_meta.json` y `<name>_emg_processed.csv/.png` sin errores.
