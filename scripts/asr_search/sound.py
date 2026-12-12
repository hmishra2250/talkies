"""Fixed offline 16 kHz audio candidates for development search.

Profiles preserve sample count and do not trim or resample. Low-cut uses a smooth,
zero-phase FFT response. Denoising uses a bounded spectral gain and a low temporal
quantile as a noise estimate. Both inspect the entire clip, so these routines do
not establish streaming latency. Noise estimation can confuse sustained speech
with noise. Adaptive level candidates abstain on stationary low-contrast input.
"""

import numpy as np

RATE = 16000
PROFILES = (
    "raw",
    "peak18",
    "peak12",
    "peak6",
    "peak3",
    "peak6_cap12",
    "peak6_cap24",
    "adaptive_quiet",
    "adaptive_speech",
    "adaptive_rms",
    "lowcut60_peak6",
    "lowcut100_peak6",
    "denoise3_peak6",
    "denoise6_peak6",
    "compress_peak6",
    "lowcut_denoise_peak6",
    "adaptive_lowcut",
)


def _db_amplitude(value):
    return 10 ** (value / 20)


def _frame_rms(x):
    """Twenty-millisecond non-overlapping windows including the last partial one."""
    starts = np.arange(0, len(x), 320)
    lengths = np.minimum(320, len(x) - starts)
    return np.sqrt(np.add.reduceat(x * x, starts) / lengths)


def _normalize(x, target=-6, cap=32):
    peak = float(np.max(np.abs(x)))
    gain = min(_db_amplitude(cap), _db_amplitude(target) / max(peak, 1e-15))
    # Preserve loud recordings. A later safety scale handles any filter overshoot.
    return x * max(1.0, gain)


def _level(x, target_rms=-24):
    levels = _frame_rms(x)
    low, high = np.quantile(levels, [0.1, 0.9])
    if high < 0.0001 or high < low * 2:
        return x.copy()
    active = levels[levels >= max(high / 4, low * 2)]
    speech = float(np.sqrt(np.mean(active * active)))
    gain = min(_db_amplitude(24), _db_amplitude(target_rms) / max(speech, 1e-15))
    gain = min(max(1.0, gain), _db_amplitude(-3) / max(float(abs(x).max()), 1e-15))
    return x * gain


def _highpass(x, cutoff):
    # Padding avoids a periodic join between the first and last sample.
    pad = 1024
    work = np.pad(x, (pad, pad))
    frequencies = np.fft.rfftfreq(len(work), 1 / RATE)
    response = frequencies**2 / np.sqrt(frequencies**4 + cutoff**4)
    y = np.fft.irfft(np.fft.rfft(work) * response, n=len(work))
    return y[pad : pad + len(x)]


def _denoise(x, reduction):
    size, hop, pad = 512, 128, 512
    work = np.pad(x, (pad, pad))
    frame_count = max(1, int(np.ceil((len(work) - size) / hop)) + 1)
    work = np.pad(work, (0, (frame_count - 1) * hop + size - len(work)))
    window = np.sqrt(np.hanning(size + 1)[:-1])
    frames = np.lib.stride_tricks.sliding_window_view(work, size)[::hop]
    spectrum = np.fft.rfft(frames * window, axis=1)
    power = np.abs(spectrum) ** 2
    noise = np.quantile(power, 0.1, axis=0)
    # The lower bound limits suppression to the named number of decibels.
    gain = np.maximum(
        _db_amplitude(-reduction), np.sqrt(np.maximum(0.0, 1 - noise / np.maximum(power, 1e-24)))
    )
    output = np.fft.irfft(spectrum * gain, n=size, axis=1) * window
    result, weights = np.zeros_like(work), np.zeros_like(work)
    for i, frame in enumerate(output):
        start = i * hop
        result[start : start + size] += frame
        weights[start : start + size] += window * window
    result /= np.maximum(weights, 1e-12)
    return result[pad : pad + len(x)]


def process(x: np.ndarray, name: str) -> np.ndarray:
    """Return a separate float64 mono waveform with matching length and finite samples.

    Finite normalized input is required. Silence and almost silent input bypass
    processing. This floor is a signal-level safeguard, not a speech detector.
    Raw is an exact numerical copy. Other profiles apply a final constant scale
    only if needed to keep sample peaks below full scale.
    """
    if name not in PROFILES:
        raise ValueError("Unknown audio profile")
    x = np.asarray(x, dtype=np.float64)
    if x.ndim != 1 or not np.isfinite(x).all() or (x.size and abs(x).max() > 1):
        raise ValueError("Expected finite normalized mono audio")
    if not x.size or name == "raw":
        return x.copy()
    if abs(x).max() < 0.0001 or np.sqrt(np.mean(x * x)) < 0.00001:
        return x.copy()
    y = x.copy()
    if name.startswith("peak"):
        target = -float(name.split("_")[0][4:])
        cap = float(name.split("cap")[1]) if "cap" in name else 32
        y = _normalize(y, target, cap)
    elif name == "adaptive_quiet":
        # Skip recordings that already have adequate level.
        y = _level(y, -26) if abs(y).max() < _db_amplitude(-20) else y
    elif name == "adaptive_speech":
        y = _level(y, -24)
    elif name == "adaptive_rms":
        y = _level(y, -20)
    elif name == "adaptive_lowcut":
        y = _level(_highpass(y, 60), -24)
    elif name.startswith("lowcut"):
        cutoff = 60 if name == "lowcut_denoise_peak6" else int(name[6:].split("_")[0])
        y = _highpass(y, cutoff)
        if name == "lowcut_denoise_peak6":
            y = _denoise(y, 3)
        y = _normalize(y)
    elif name.startswith("denoise"):
        y = _normalize(_denoise(y, float(name[7:].split("_")[0])))
    elif name == "compress_peak6":
        threshold = 0.03
        absolute = abs(y)
        y = np.sign(y) * np.where(
            absolute <= threshold, absolute, threshold * (absolute / threshold) ** 0.7
        )
        y = _normalize(y)
    peak = float(abs(y).max())
    if peak > 0.999:
        y *= 0.999 / peak
    return y
