# -*- coding: utf-8 -*-
"""
Digital Signal Processing (DSP) functions for the sEMG pipeline.

Paper pipeline:
  * Real time:        60 Hz notch via FFT -> remove component -> inverse FFT.
  * Post-acquisition: 6th-order Butterworth low-pass (10 Hz) -> Hilbert envelope.

Aliasing note: when sEMG arrives at ~100 Hz, Nyquist is 50 Hz and any residual
60 Hz power-line tone folds to |60 - 100| = 40 Hz. Every notch here therefore
targets the aliased frequency computed by ``alias_frequency``.

Leads-off note: detached electrodes emit NaN samples. All filters interpolate
over non-finite gaps for continuous transform stability and restore NaN at the
original gap positions in the output.
"""

from typing import List, Optional, Tuple

import numpy as np
from scipy import signal as scipy_signal

from acquisition_systems.common.utils import RingBuffer


def alias_frequency(freq: float, fs: float) -> float:
    """Frequency (0..fs/2) at which a real tone of ``freq`` appears when sampled at ``fs``."""
    if fs <= 0:
        raise ValueError("fs must be positive")
    return float(abs(freq - fs * round(freq / fs)))


def powerline_targets(fs: float, f0: float = 60.0, harmonics: int = 1, min_hz: float = 0.5) -> List[float]:
    """Aliased power-line frequencies to remove (DC aliases are skipped)."""
    targets: List[float] = []
    for k in range(1, max(1, int(harmonics)) + 1):
        f = alias_frequency(f0 * k, fs)
        if f < min_hz or f > fs / 2.0:
            continue
        if all(abs(f - t) > 1e-6 for t in targets):
            targets.append(f)
    return targets


def _prepare_1d(signal: np.ndarray, fs: float) -> Tuple[np.ndarray, np.ndarray]:
    """Validate 1D signal & fs; return (interpolated_finite_array, finite_mask)."""
    values = np.asarray(signal, dtype=float)
    if fs <= 0:
        raise ValueError("fs must be positive")
    if values.ndim != 1:
        raise ValueError("signal must be one-dimensional")
    finite = np.isfinite(values)
    if values.size == 0 or finite.all():
        return values, finite
    if not finite.any():
        return values.copy(), finite
    idx = np.arange(values.size, dtype=float)
    filled = values.copy()
    filled[~finite] = np.interp(idx[~finite], idx[finite], values[finite])
    return filled, finite


def _bin_centred_length(n: int, fs: float, targets: List[float], max_trim: int = 200) -> int:
    """Largest length <= n for which every target falls exactly on an FFT bin."""
    for length in range(n, max(8, n - max_trim) - 1, -1):
        if all(abs(t * length / fs - round(t * length / fs)) < 1e-6 for t in targets):
            return length
    return n


def _notch_block(x: np.ndarray, fs: float, targets: List[float], bandwidth_hz: float) -> np.ndarray:
    n = x.size
    # Remove the straight line joining the end points so periodic extension is
    # continuous and record edges do not leak into the notch band.
    line = x[0] + (x[-1] - x[0]) * np.arange(n) / (n - 1)
    spectrum = np.fft.rfft(x - line)
    freqs = np.fft.rfftfreq(n, 1.0 / fs)
    half = bandwidth_hz / 2.0
    mask = np.ones_like(freqs)
    for target in targets:
        d = np.abs(freqs - target)
        gain = np.where(d <= half, 0.0, 1.0)
        ramp = (d > half) & (d < 2.0 * half)
        gain[ramp] = 0.5 * (1.0 - np.cos(np.pi * (d[ramp] - half) / half))
        mask = np.minimum(mask, gain)
    return np.fft.irfft(spectrum * mask, n=n) + line


def fft_notch(
    signal: np.ndarray,
    fs: float,
    f0: float = 60.0,
    bandwidth_hz: float = 2.0,
    harmonics: int = 1,
) -> np.ndarray:
    """
    Power-line notch as in the paper: FFT -> remove -> inverse FFT.

    Artfact-free at record edges via bin-centred analysis length, end-point
    linear detrending, and a raised-cosine stopband transition. Non-finite
    (leads-off) gaps are interpolated for transform continuity and restored to
    NaN afterwards.
    """
    values, finite = _prepare_1d(signal, fs)
    if bandwidth_hz <= 0:
        raise ValueError("bandwidth_hz must be positive")
    n = values.size
    targets = powerline_targets(fs, f0, harmonics)
    if n < 8 or not targets or not finite.any():
        return np.asarray(signal, dtype=float).copy()

    length = _bin_centred_length(n, fs, targets)
    if length == n:
        out = _notch_block(values, fs, targets, bandwidth_hz)
    else:
        out = np.empty(n)
        out[n - length:] = _notch_block(values[n - length:], fs, targets, bandwidth_hz)
        out[:n - length] = _notch_block(values[:length], fs, targets, bandwidth_hz)[:n - length]
    if not finite.all():
        out[~finite] = np.nan
    return out


def iir_notch_sos(fs: float, f0: float = 60.0, bandwidth_hz: float = 2.0, harmonics: int = 1) -> Optional[np.ndarray]:
    """Second-order notch sections at the aliased power-line frequencies."""
    sections = []
    for target in powerline_targets(fs, f0, harmonics):
        if target >= fs / 2.0:
            continue  # iirnotch requires 0 < w0 < Nyquist
        q = max(target / bandwidth_hz, 0.5)
        b, a = scipy_signal.iirnotch(target, q, fs=fs)
        sections.append(scipy_signal.tf2sos(b, a))
    return np.vstack(sections) if sections else None


class StreamingIIRNotch:
    """Causal notch with persistent state: O(new samples) per call, NaN-safe."""

    def __init__(self, fs: float, f0: float = 60.0, bandwidth_hz: float = 2.0, harmonics: int = 1):
        self.sos = iir_notch_sos(fs, f0, bandwidth_hz, harmonics)
        self._zi: Optional[np.ndarray] = None

    def reset(self) -> None:
        self._zi = None

    def process(self, chunk: np.ndarray) -> np.ndarray:
        x = np.asarray(chunk, dtype=float)
        if self.sos is None or x.size == 0:
            return x.copy()
        finite = np.isfinite(x)
        if not finite.any():
            self._zi = None
            return np.full(x.size, np.nan, dtype=float)
        if finite.all():
            if self._zi is None:
                self._zi = scipy_signal.sosfilt_zi(self.sos) * x[0]
            y, self._zi = scipy_signal.sosfilt(self.sos, x, zi=self._zi)
            return y

        # Process contiguous finite runs independently so NaN never poisons _zi.
        out = np.full(x.size, np.nan, dtype=float)
        i = 0
        while i < x.size:
            if not finite[i]:
                self._zi = None
                i += 1
                continue
            j = i
            while j < x.size and finite[j]:
                j += 1
            seg = x[i:j]
            if self._zi is None:
                self._zi = scipy_signal.sosfilt_zi(self.sos) * seg[0]
            y, self._zi = scipy_signal.sosfilt(self.sos, seg, zi=self._zi)
            out[i:j] = y
            i = j
        return out


class RealtimeEmgFilter:
    """
    Fixed-size display filter for the GUIs.

    ``method="fft"`` recomputes the paper's FFT notch over a fixed window on
    every call (constant cost, independent of recording length).
    ``method="iir"`` filters only the new samples with a streaming notch.
    """

    def __init__(self, fs: float, window_s: float = 5.0, method: str = "fft",
                 f0: float = 60.0, bandwidth_hz: float = 2.0, harmonics: int = 1):
        if method not in ("fft", "iir"):
            raise ValueError("method must be 'fft' or 'iir'")
        self.fs = float(fs)
        self.method = method
        self.f0, self.bandwidth_hz, self.harmonics = f0, bandwidth_hz, harmonics
        capacity = max(16, int(round(window_s * fs)))
        self._t = RingBuffer(capacity)
        self._raw = RingBuffer(capacity)
        self._filt = RingBuffer(capacity)
        self._iir = StreamingIIRNotch(fs, f0, bandwidth_hz, harmonics) if method == "iir" else None

    def clear(self) -> None:
        self._t.clear()
        self._raw.clear()
        self._filt.clear()
        if self._iir is not None:
            self._iir.reset()

    def extend(self, times: np.ndarray, values: np.ndarray) -> None:
        values = np.asarray(values, dtype=float)
        if values.size == 0:
            return
        self._t.extend(times)
        self._raw.extend(values)
        if self._iir is not None:
            self._filt.extend(self._iir.process(values))

    def window(self) -> Tuple[np.ndarray, np.ndarray]:
        t = self._t.values()
        if self._iir is not None:
            return t, self._filt.values()
        raw = self._raw.values()
        if raw.size < 8:
            return t, raw
        return t, fft_notch(raw, self.fs, self.f0, self.bandwidth_hz, self.harmonics)


def butter_lowpass_sos(fs: float, cutoff_hz: float = 10.0, order: int = 6) -> np.ndarray:
    """6th-order Butterworth low-pass (paper) as numerically stable SOS sections."""
    if cutoff_hz >= fs / 2.0:
        raise ValueError(f"cutoff {cutoff_hz} Hz must be below Nyquist ({fs / 2.0:.2f} Hz)")
    return scipy_signal.butter(order, cutoff_hz, btype="low", fs=fs, output="sos")


def lowpass_filter(x: np.ndarray, fs: float, cutoff_hz: float = 10.0, order: int = 6,
                   zero_phase: bool = True) -> np.ndarray:
    """
    Apply the Butterworth low-pass. ``zero_phase`` (default) runs forward and
    backward so smoothing introduces no lag relative to CoP/angle.
    """
    values, finite = _prepare_1d(x, fs)
    if values.size == 0 or not finite.any():
        return np.asarray(x, dtype=float).copy()
    sos = butter_lowpass_sos(fs, cutoff_hz, order)
    if not zero_phase:
        y, _ = scipy_signal.sosfilt(sos, values, zi=scipy_signal.sosfilt_zi(sos) * values[0])
    else:
        try:
            y = scipy_signal.sosfiltfilt(sos, values)
        except ValueError:
            y, _ = scipy_signal.sosfilt(sos, values, zi=scipy_signal.sosfilt_zi(sos) * values[0])
    if not finite.all():
        y = y.copy()
        y[~finite] = np.nan
    return y


def hilbert_envelope(x: np.ndarray, pad_fraction: float = 0.1) -> np.ndarray:
    """Amplitude envelope |x + j*H{x}| with mirror padding to suppress edge artefacts."""
    values = np.asarray(x, dtype=float)
    n = values.size
    if n < 4:
        return np.abs(values)
    finite = np.isfinite(values)
    if not finite.any():
        return values.copy()
    work = values
    if not finite.all():
        idx = np.arange(n, dtype=float)
        work = values.copy()
        work[~finite] = np.interp(idx[~finite], idx[finite], values[finite])
    pad = min(n - 1, max(1, int(pad_fraction * n)))
    padded = np.pad(work, pad, mode="reflect")
    env = np.abs(scipy_signal.hilbert(padded))[pad:pad + n]
    if not finite.all():
        env = env.copy()
        env[~finite] = np.nan
    return env
