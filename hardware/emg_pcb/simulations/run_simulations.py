"""
Exact Circuit & On-MCU DSP Verification Suite for the sEMG PCB Module (Rev 2.0)
Hardware: ESP32-C3-WROOM-02-N4 + AD8232ACPZ-R7 (100% JLCPCB Basic Passives)

Verifies:
  1. Coupled nodal AC analysis of the exact AD8232 Rev 2.0 front-end
     (R1=R2=10k, R3=R4=R5=10M, C1=C2=100nF, R6=R8=120k, R7=R9=9.1k, R10=82k,
      C3=3.3nF, C4=1.0nF) + ESP32-C3 ADC level scaler (R23=10k, R29=22k, C13=10nF).
  2. Exact digital frequency response of the ESP32-C3 1000 Hz DSP chain
     (pre-rectification 60 Hz IIR notch Q=15 + 4th-order 10 Hz Butterworth LPF).
  3. End-to-end transient simulation (1.5 mV sEMG burst + 60 Hz ambient hum +
     input noise -> AD8232 -> ADC divider -> 1000 Hz firmware DSP -> 100 Hz BLE).
  4. Saves diagnostic figures into docs/images/ and metrics into simulation_results.json.
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import signal

SIM_DIR = Path(__file__).resolve().parent
DOCS_IMG_DIR = SIM_DIR.parent / "docs" / "images"
DOCS_IMG_DIR.mkdir(parents=True, exist_ok=True)

# Exact Rev 2.0 PCB values
R1 = R2 = 10e3
R3 = R4 = R5 = 10e6
C1 = C2 = 100e-9
R6 = R8 = 120e3
R7 = R9 = 9.1e3
R10 = 82e3
C3 = 3.3e-9
C4 = 1.0e-9
R23 = 10e3
R29 = 22e3
C13 = 10e-9

G_IA = 100.0
G_OP = 1.0 + R10 / R9          # 10.01099
K_IN = R3 / (R3 + R1)          # 0.99900
K_ADC = R29 / (R23 + R29)      # 0.68750 (22/32)
R_ADC_TH = (R23 * R29) / (R23 + R29)  # 6875 Ohm


def coupled_ad8232_response(freqs_hz: np.ndarray):
    """Exact coupled 3-node AC nodal transfer function of AD8232 + ADC RC scaler."""
    s = 1j * 2.0 * np.pi * freqs_hz
    # Stage 1: IA with HPDRIVE/HPSENSE feedback loop (exact datasheet fc1 = 100/(2*pi*R5*C1))
    h_ia = K_IN * G_IA * (s * R5 * C1) / (s * R5 * C1 + G_IA)
    # Stage 2: AC coupling (C2, R6) directly coupled to Sallen-Key LPF (R7, R8, C3, C4, G_OP)
    a00 = s * C2 + 1.0 / R6 + 1.0 / R7
    a01 = -1.0 / R7
    a11 = 1.0 / R7 + 1.0 / R8 + s * C4
    a12 = -1.0 / R8 - s * C4 * G_OP
    a21 = -1.0 / R8
    a22 = 1.0 / R8 + s * C3
    det = a00 * (a11 * a22 - a12 * a21) - a01 * a01 * a22
    v_p = (s * C2 * h_ia) * (1.0 / (R7 * R8)) / det
    h_ad8232 = G_OP * v_p
    # Stage 3: ADC level-scaling divider + kickback capacitor
    h_pad = K_ADC / (1.0 + s * R_ADC_TH * C13)
    h_adc_raw = h_ad8232 * h_pad
    h_adc_compensated = h_adc_raw / K_ADC
    return h_ad8232, h_adc_raw, h_adc_compensated


def coupled_ad8232_state_space():
    """Exact continuous-time rational transfer function for time-domain simulation."""
    # Multiply out the exact polynomial coefficients of H_ia(s) * H_stage2(s) * H_pad(s):
    # Stage 1: num1 = [K_IN*G_IA*R5*C1, 0], den1 = [R5*C1, G_IA]
    num1 = np.array([K_IN * G_IA * R5 * C1, 0.0])
    den1 = np.array([R5 * C1, G_IA])

    # Stage 2: numerator = G_OP * (C2 / (R7*R8)) * s
    # det(s) = (C2*s + g00) * ((C4*s + g11)*(C3*s + g22) + g21*(G_OP*C4*s + g21)) - g01^2 * (C3*s + g22)
    g00 = 1.0 / R6 + 1.0 / R7
    g01 = 1.0 / R7
    g11 = 1.0 / R7 + 1.0 / R8
    g21 = 1.0 / R8
    g22 = 1.0 / R8

    p_a00 = np.array([C2, g00])
    p_a11 = np.array([C4, g11])
    p_a22 = np.array([C3, g22])
    p_cross = np.array([g21 * G_OP * C4, g21 * g21])
    inner = np.polyadd(np.polymul(p_a11, p_a22), p_cross)
    det2 = np.polysub(np.polymul(p_a00, inner), (g01 * g01) * p_a22)
    num2 = np.array([G_OP * C2 / (R7 * R8), 0.0])

    # Stage 3: H_pad(s) = K_ADC / (R_ADC_TH*C13*s + 1)
    num3 = np.array([K_ADC])
    den3 = np.array([R_ADC_TH * C13, 1.0])

    num_ad = np.polymul(num1, num2)
    den_ad = np.polymul(den1, den2 := det2)
    num_adc = np.polymul(num_ad, num3)
    den_adc = np.polymul(den_ad, den3)
    return signal.TransferFunction(num_ad, den_ad), signal.TransferFunction(num_adc, den_adc)


def run_all() -> dict:
    plt.rcParams.update({
        "font.size": 10,
        "axes.titlesize": 11,
        "axes.labelsize": 10,
        "figure.dpi": 150,
    })

    # ------------------------------------------------------------------
    # 1. Analog Front-End Bode Plot (AD8232 + ADC Scaler)
    # ------------------------------------------------------------------
    freqs_bp = np.logspace(0, 4.3, 3000)
    h_ad, _, h_adc_comp = coupled_ad8232_response(freqs_bp)
    mag_ad_db = 20.0 * np.log10(np.abs(h_ad))
    mag_adc_db = 20.0 * np.log10(np.abs(h_adc_comp))
    phase_deg = np.unwrap(np.angle(h_adc_comp)) * 180.0 / np.pi

    mid_idx = int(np.argmin(np.abs(freqs_bp - 100.0)))
    pk_idx = int(np.argmax(mag_adc_db))
    mid_gain_db = float(mag_adc_db[mid_idx])
    mid_gain_v = float(np.abs(h_adc_comp[mid_idx]))
    peaking_db = float(mag_adc_db[pk_idx] - mid_gain_db)

    target_3db = mid_gain_db - 3.0103
    f_low_3db = float(np.interp(target_3db, mag_adc_db[:pk_idx + 1], freqs_bp[:pk_idx + 1]))
    f_high_3db = float(np.interp(target_3db, mag_adc_db[pk_idx:][::-1], freqs_bp[pk_idx:][::-1]))
    f_high_ad = float(np.interp(mag_ad_db[mid_idx] - 3.0103, mag_ad_db[pk_idx:][::-1], freqs_bp[pk_idx:][::-1]))

    # Worst-case ±20% capacitor stability check
    stab_margin = ((R7 + R8) * (0.8 * C3) - (G_OP - 1.0) * R7 * (1.2 * C4)) / ((R7 + R8) * (0.8 * C3))

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(8.8, 5.8), sharex=True)
    ax1.semilogx(freqs_bp, mag_adc_db, color="#1565C0", linewidth=2.2,
                 label=f"AD8232 + ADC Scaler (G={mid_gain_v:.0f}, -3 dB: {f_low_3db:.1f}-{f_high_3db:.1f} Hz)")
    ax1.semilogx(freqs_bp, mag_ad_db, color="#64B5F6", linestyle="--", linewidth=1.3,
                 label=f"AD8232_OUT alone (-3 dB high: {f_high_ad:.1f} Hz)")
    ax1.axhline(target_3db, color="#FB8C00", linestyle=":", linewidth=1.2,
                label=f"-3 dB threshold ({target_3db:.1f} dB)")
    ax1.axvline(f_low_3db, color="#2E7D32", linestyle=":", linewidth=1.3)
    ax1.axvline(f_high_3db, color="#C62828", linestyle=":", linewidth=1.3)
    ax1.axvspan(20.0, 450.0, color="#4CAF50", alpha=0.10, label="SENIAM sEMG Band (20-450 Hz)")
    ax1.set_ylabel("Gain (dB V/V)")
    ax1.set_title("Rev 2.0 Analog Front-End: AD8232 (Fig. 55 + Fig. 60) + ESP32-C3 ADC Scaler")
    ax1.set_ylim(20, 66)
    ax1.grid(True, which="both", linestyle="--", alpha=0.45)
    ax1.legend(loc="lower center", fontsize=8.3, ncol=2)

    ax2.semilogx(freqs_bp, phase_deg, color="#00838F", linewidth=1.7)
    ax2.axvline(f_low_3db, color="#2E7D32", linestyle=":", linewidth=1.1)
    ax2.axvline(f_high_3db, color="#C62828", linestyle=":", linewidth=1.1)
    ax2.set_xlabel("Frequency (Hz)")
    ax2.set_ylabel("Phase (deg)")
    ax2.grid(True, which="both", linestyle="--", alpha=0.45)
    fig.tight_layout()
    fig.savefig(DOCS_IMG_DIR / "bode_ad8232_bandpass.png", dpi=180)
    plt.close(fig)

    # ------------------------------------------------------------------
    # 2. On-MCU 1000 Hz Digital DSP Frequency Response (Notch + 4th-Order 10 Hz LPF)
    # ------------------------------------------------------------------
    fs_adc = 1000.0
    b_n, a_n = signal.iirnotch(60.0, 15.0, fs=fs_adc)
    sos_lpf = signal.butter(4, 10.0, btype="low", fs=fs_adc, output="sos")

    freqs_d = np.logspace(-1, np.log10(499.0), 2500)
    _, h_notch = signal.freqz(b_n, a_n, worN=freqs_d, fs=fs_adc)
    _, h_lpf = signal.sosfreqz(sos_lpf, worN=freqs_d, fs=fs_adc)

    mag_notch_db = 20.0 * np.log10(np.maximum(np.abs(h_notch), 1e-12))
    mag_lpf_db = 20.0 * np.log10(np.maximum(np.abs(h_lpf), 1e-12))

    atten_10hz = float(np.interp(10.0, freqs_d, mag_lpf_db))
    atten_50hz = float(np.interp(50.0, freqs_d, mag_lpf_db))
    atten_60hz = float(np.interp(60.0, freqs_d, mag_lpf_db))
    atten_100hz = float(np.interp(100.0, freqs_d, mag_lpf_db))
    notch_60hz = float(np.interp(60.0, freqs_d, mag_notch_db))

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(8.8, 5.8), sharex=True)
    ax1.semilogx(freqs_d, mag_lpf_db, color="#6A1B9A", linewidth=2.2,
                 label="4th-Order Butterworth LPF (fc=10 Hz @ fs=1000 Hz)")
    ax1.axhline(-40.0, color="#D32F2F", linestyle="--", linewidth=1.2, label="Anti-Aliasing Spec (-40 dB @ 50 Hz)")
    ax1.axvline(10.0, color="#2E7D32", linestyle=":", linewidth=1.2, label=f"fc = 10.0 Hz ({atten_10hz:.2f} dB)")
    ax1.axvline(50.0, color="#E65100", linestyle="-.", linewidth=1.2, label=f"Nyquist 50 Hz ({atten_50hz:.2f} dB)")
    ax1.axvline(60.0, color="#1565C0", linestyle=":", linewidth=1.2, label=f"60 Hz ({atten_60hz:.2f} dB)")
    ax1.set_ylabel("Envelope LPF (dB)")
    ax1.set_title("ESP32-C3 On-MCU 1000 Hz DSP: 4th-Order 10 Hz Anti-Aliasing LPF & Pre-Rectification 60 Hz Notch")
    ax1.set_ylim(-100, 5)
    ax1.grid(True, which="both", linestyle="--", alpha=0.45)
    ax1.legend(loc="lower left", fontsize=8.3)

    ax2.semilogx(freqs_d, mag_notch_db, color="#00695C", linewidth=1.8,
                 label=f"Pre-Rectification 60 Hz IIR Notch (Q=15, {notch_60hz:.1f} dB @ 60 Hz)")
    ax2.set_xlabel("Frequency (Hz)")
    ax2.set_ylabel("Notch (dB)")
    ax2.set_ylim(-60, 5)
    ax2.grid(True, which="both", linestyle="--", alpha=0.45)
    ax2.legend(loc="lower left", fontsize=8.3)
    fig.tight_layout()
    fig.savefig(DOCS_IMG_DIR / "bode_dsp_1khz.png", dpi=180)
    plt.close(fig)

    # ------------------------------------------------------------------
    # 3. End-to-End Transient Simulation (Analog Front-End -> 1000 Hz DSP -> 100 Hz BLE)
    # ------------------------------------------------------------------
    tf_ad, tf_adc = coupled_ad8232_state_space()
    fs_sim = 10000.0
    t = np.arange(0.0, 3.0, 1.0 / fs_sim)
    vref = 1.65
    rng = np.random.default_rng(42)

    env_true = np.zeros_like(t)
    for t_start in (0.5, 1.8):
        mask = (t >= t_start) & (t <= t_start + 0.8)
        phase = (t[mask] - t_start) / 0.8
        env_true[mask] = 0.5 * (1.0 - np.cos(2.0 * np.pi * phase))

    carrier = 0.70 * np.sin(2.0 * np.pi * 85.0 * t) + 0.45 * np.sin(2.0 * np.pi * 140.0 * t + 0.7)
    carrier /= np.max(np.abs(carrier))
    hum_60hz = 0.15e-3 * np.sin(2.0 * np.pi * 60.0 * t)   # deliberate 150 uV 60 Hz interference
    noise_in = rng.normal(0.0, 1.2e-6, size=t.size)
    v_in_diff = 1.2e-3 * env_true * carrier + hum_60hz + noise_in

    _, v_ad_ac, _ = signal.lsim(tf_ad, U=v_in_diff, T=t)
    v_ad = np.clip(vref + v_ad_ac, 0.05, 3.25)

    _, v_adc_ac, _ = signal.lsim(tf_adc, U=v_in_diff, T=t)
    v_adc_cont = np.clip(vref * K_ADC + v_adc_ac, 0.0, 2.5)  # ESP32-C3 linear 0-2.5 V window!

    # Sample at 1000 Hz inside ESP32-C3 (quantized to 12-bit ~ 0.61 mV/LSB)
    step_1k = int(fs_sim / fs_adc)
    t_1k = t[::step_1k]
    v_adc_1k = np.round(v_adc_cont[::step_1k] / (2.5 / 4096.0)) * (2.5 / 4096.0)
    v_rec_1k = v_adc_1k / K_ADC

    # Exact mirror of esp32_firmware.ino dspStep()
    vref_est = 1.65
    v_ac_1k = np.empty_like(v_rec_1k)
    for idx, val in enumerate(v_rec_1k):
        vref_est += 0.0031366 * (val - vref_est)
        v_ac_1k[idx] = val - vref_est
    v_notched = signal.lfilter(b_n, a_n, v_ac_1k)
    v_rect = np.clip(1.8 * np.abs(v_notched), 0.0, 3.3)
    v_env_1k = np.clip(signal.sosfilt(sos_lpf, v_rect), 0.0, 3.3)

    # Decimate 10:1 -> 100 Hz BLE output
    t_100 = t_1k[::10]
    v_env_100 = v_env_1k[::10]

    # Measure resting noise with zero hum (shorted input test #5)
    _, v_adc_noise_ac, _ = signal.lsim(tf_adc, U=noise_in, T=t)
    v_adc_noise_1k = np.clip(vref * K_ADC + v_adc_noise_ac[::step_1k], 0.0, 2.5) / K_ADC
    v_env_noise = signal.sosfilt(sos_lpf, np.clip(1.8 * np.abs(v_adc_noise_1k - vref), 0.0, 3.3))
    rest_mask = (t_1k >= 0.2) & (t_1k <= 0.45)
    resting_noise_pp_mv = float((v_env_noise[rest_mask].max() - v_env_noise[rest_mask].min()) * 1000.0)
    resting_baseline_mv = float(v_env_noise[rest_mask].mean() * 1000.0)

    fig, axes = plt.subplots(3, 1, figsize=(9.0, 7.2), sharex=True)
    axes[0].plot(t, v_in_diff * 1e3, color="#37474F", linewidth=0.6, label="Electrode Diff Input (sEMG + 150 uV 60 Hz hum)")
    axes[0].plot(t, 1.2 * env_true, color="#D32F2F", linewidth=1.4, linestyle="--", label="True Activation Envelope (1.2 mV peak)")
    axes[0].set_ylabel("Input (mV)")
    axes[0].set_title("End-to-End Rev 2.0 Simulation: AD8232 -> ADC Scaler -> 1 kHz MCU DSP -> 100 Hz BLE")
    axes[0].legend(loc="upper right", fontsize=8.3)
    axes[0].grid(True, linestyle="--", alpha=0.45)

    axes[1].plot(t, v_ad, color="#90CAF9", linewidth=0.5, label="AD8232_OUT (centered 1.65 V, 0-3.3 V)")
    axes[1].plot(t, v_adc_cont, color="#1565C0", linewidth=0.6, label="ESP32-C3 GPIO4 ADC_EMG (scaled 0-2.27 V, zero clipping)")
    axes[1].axhline(2.5, color="#D32F2F", linestyle=":", linewidth=1.1, label="ESP32-C3 ADC linear limit (2.5 V)")
    axes[1].set_ylabel("Voltage (V)")
    axes[1].set_ylim(-0.1, 3.4)
    axes[1].legend(loc="upper right", fontsize=8.3)
    axes[1].grid(True, linestyle="--", alpha=0.45)

    axes[2].plot(t_1k, v_env_1k, color="#6A1B9A", linewidth=1.6, label="On-MCU Envelope @ 1000 Hz (Notch + Rect + 4th-Ord 10 Hz LPF)")
    axes[2].plot(t_100, v_env_100, ".", color="#C62828", markersize=3.8, label="BLE NUS Output (100 Hz decimated)")
    axes[2].set_xlabel("Time (s)")
    axes[2].set_ylabel("Output (V)")
    axes[2].set_ylim(-0.05, 1.8)
    axes[2].legend(loc="upper right", fontsize=8.3)
    axes[2].grid(True, linestyle="--", alpha=0.45)

    fig.tight_layout()
    fig.savefig(DOCS_IMG_DIR / "transient_chain_rev2.png", dpi=180)
    plt.close(fig)

    summary = {
        "pcb_revision": "Rev 2.0 (ESP32-C3-WROOM-02-N4 + AD8232ACPZ-R7)",
        "ad8232_analog_bandpass": {
            "midband_gain_v_per_v": round(mid_gain_v, 2),
            "midband_gain_db": round(mid_gain_db, 2),
            "passband_peaking_db": round(peaking_db, 3),
            "f_low_3db_hz": round(f_low_3db, 2),
            "f_high_3db_adc_hz": round(f_high_3db, 2),
            "f_high_3db_ad8232_out_hz": round(f_high_ad, 2),
            "adc_divider_ratio": round(K_ADC, 4),
            "adc_max_voltage_v": round(3.3 * K_ADC, 3),
            "sallen_key_worst_case_stability_margin": round(float(stab_margin), 3),
        },
        "mcu_1khz_dsp": {
            "adc_rate_hz": int(fs_adc),
            "output_rate_hz": 100,
            "pre_rect_notch_60hz_db": round(notch_60hz, 2),
            "butterworth_4th_10hz_db": round(atten_10hz, 2),
            "attenuation_at_50hz_nyquist_db": round(atten_50hz, 2),
            "attenuation_at_60hz_mains_db": round(atten_60hz, 2),
            "attenuation_at_100hz_fs_db": round(atten_100hz, 2),
            "meets_40db_at_50hz_requirement": bool(atten_50hz <= -40.0),
        },
        "transient_and_noise_tests": {
            "resting_baseline_mv": round(resting_baseline_mv, 2),
            "resting_noise_pp_mv": round(resting_noise_pp_mv, 3),
            "meets_10mv_pp_noise_spec": bool(resting_noise_pp_mv < 10.0),
            "adc_peak_voltage_v": round(float(v_adc_cont.max()), 3),
            "adc_within_esp32c3_linear_limit": bool(v_adc_cont.max() < 2.5),
            "burst_peak_output_v": round(float(v_env_100.max()), 3),
        },
    }

    (SIM_DIR / "simulation_results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    run_all()
