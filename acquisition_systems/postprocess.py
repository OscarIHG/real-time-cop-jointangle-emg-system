# -*- coding: utf-8 -*-
"""
Post-acquisition sEMG processing (paper Sec. 3.3):
  notch (already in emg_notch_V) -> 6th-order Butterworth low-pass at 10 Hz
  -> Hilbert amplitude envelope.

Uses only stdlib ``csv`` + ``numpy`` (no pandas dependency). Works on the
native-rate ``<base>_emg.csv`` and resolves a merged ``<base>.csv`` to its
``<base>_emg.csv`` sibling when present.
"""
import csv
import math
import os
from typing import Optional, Tuple

import numpy as np

from acquisition_systems.common.dsp import fft_notch, hilbert_envelope, lowpass_filter


def resolve_emg_csv(csv_path: str) -> str:
    if csv_path.endswith("_emg.csv"):
        return csv_path
    candidate = csv_path[:-4] + "_emg.csv" if csv_path.endswith(".csv") else csv_path + "_emg.csv"
    return candidate if os.path.exists(candidate) else csv_path


def _parse_float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def _read_emg_csv(path: str) -> Tuple[np.ndarray, np.ndarray, Optional[np.ndarray]]:
    with open(path, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []
        if "time_s" not in fields or "emg_V" not in fields:
            raise ValueError("CSV does not contain 'time_s' and 'emg_V' columns")
        has_notch = "emg_notch_V" in fields
        times, raw, notch = [], [], []
        for row in reader:
            t_val = _parse_float(row.get("time_s", ""))
            if not math.isfinite(t_val):
                continue
            times.append(t_val)
            raw.append(_parse_float(row.get("emg_V", "")))
            if has_notch:
                notch.append(_parse_float(row.get("emg_notch_V", "")))
    t_arr = np.asarray(times, dtype=float)
    raw_arr = np.asarray(raw, dtype=float)
    notch_arr = np.asarray(notch, dtype=float) if has_notch else None
    return t_arr, raw_arr, notch_arr


def process_emg_csv(csv_path: str, png_path: Optional[str] = None, cutoff_hz: float = 10.0,
                    order: int = 6, powerline_hz: float = 60.0, verbose: bool = True) -> str:
    source = resolve_emg_csv(csv_path)
    if verbose:
        print(f"Loading data from: {source}")
    t, raw, existing_notch = _read_emg_csv(source)
    if raw.size < 8 or not np.isfinite(raw).any():
        raise ValueError("at least 8 EMG samples are required for processing")

    dt = np.diff(t)
    dt = dt[np.isfinite(dt) & (dt > 0)]
    if dt.size == 0:
        raise ValueError("EMG timestamps must be strictly increasing")
    fs = 1.0 / float(np.median(dt))
    if verbose:
        print(f"Detected Sampling Frequency (fs): {fs:.2f} Hz")
    if fs <= 2.0 * cutoff_hz:
        raise ValueError(f"detected fs={fs:.2f} Hz is too low for a {cutoff_hz} Hz low-pass")

    # Reuse recorded notch column when finite wherever raw is finite.
    if existing_notch is not None and np.isfinite(existing_notch[np.isfinite(raw)]).all():
        notch = existing_notch
    else:
        notch = fft_notch(raw, fs, powerline_hz)

    smoothed = lowpass_filter(notch, fs, cutoff_hz, order)   # 6th order, zero phase
    envelope = hilbert_envelope(smoothed)

    root, _ = os.path.splitext(source)
    out_path = root + "_processed.csv"
    table = np.column_stack([t, raw, notch, smoothed, envelope])
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        f.write("time_s,emg_V,emg_notch_V,emg_smoothed,emg_envelope\n")
        np.savetxt(f, table, delimiter=",", fmt="%.9g")
    if verbose:
        print(f"Saved processed data to: {out_path}")

    if png_path:
        save_plot(t, raw, notch, smoothed, envelope, fs, png_path)
        if verbose:
            print(f"Saved figure to: {png_path}")
    return out_path


def _finite_for_spectrum(sig: np.ndarray) -> np.ndarray:
    x = np.asarray(sig, dtype=float)
    finite = np.isfinite(x)
    if finite.all():
        return x
    if not finite.any():
        return np.zeros_like(x)
    idx = np.arange(x.size, dtype=float)
    filled = x.copy()
    filled[~finite] = np.interp(idx[~finite], idx[finite], x[finite])
    return filled


def save_plot(t, raw, notch, smoothed, envelope, fs, png_path: str) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(11, 6), dpi=100)
    FigureCanvasAgg(fig)
    ax1, ax2 = fig.subplots(2, 1)
    ax1.plot(t, raw, color="0.6", lw=0.8, label="Raw (ESP32-C3)")
    ax1.plot(t, notch, color="#0072B2", lw=0.8, label="Notch (alias-aware FFT)")
    ax1.plot(t, smoothed, color="#D55E00", lw=1.5, label="Butterworth 6th, 10 Hz")
    ax1.plot(t, envelope, color="#009E73", lw=1.5, label="Hilbert envelope")
    ax1.set_xlabel("Time [s]")
    ax1.set_ylabel("Amplitude [V]")
    ax1.legend(loc="upper right", fontsize=8)
    ax1.set_title("Abdominal EMG - post-acquisition processing")
    for sig, label, color in ((raw, "Raw", "0.6"), (notch, "Notch", "#0072B2")):
        x = _finite_for_spectrum(sig)
        x = x - np.mean(x)
        spec = np.abs(np.fft.rfft(x * np.hanning(x.size))) / max(1, x.size)
        f = np.fft.rfftfreq(x.size, 1.0 / fs)
        ax2.semilogy(f, spec + 1e-9, color=color, lw=0.8, label=label)
    ax2.set_xlabel("Frequency [Hz]")
    ax2.set_ylabel("|X(f)|")
    ax2.legend(fontsize=8)
    ax2.set_title("Spectrum (60 Hz interference appears at its alias)")
    fig.tight_layout()
    fig.savefig(png_path)
