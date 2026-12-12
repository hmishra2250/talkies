import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sound  # noqa: E402


def fixture_signal(length=16723):
    t = np.arange(length) / sound.RATE
    return 0.015 * np.sin(2 * np.pi * 250 * t) * (0.2 + 0.8 * (np.sin(t * 8) > 0))


@pytest.mark.parametrize("name", sound.PROFILES)
def test_shape_samples_and_original_preserved(name):
    x = fixture_signal()
    original = x.copy()
    y = sound.process(x, name)
    assert y.shape == x.shape and np.isfinite(y).all()
    assert abs(y).max() <= 0.999
    assert np.array_equal(x, original)
    assert not np.shares_memory(x, y)
    if name == "raw":
        assert np.array_equal(x, y)


@pytest.mark.parametrize("name", sound.PROFILES)
def test_silence_and_tiny_background_bypass(name):
    for x in (np.array([]), np.zeros(37), np.full(721, 0.000001)):
        assert np.array_equal(sound.process(x, name), x)


@pytest.mark.parametrize("name", sound.PROFILES)
def test_final_impulse_is_not_cut_or_shifted(name):
    x = np.zeros(16723)
    x[-1] = 0.2
    y = sound.process(x, name)
    assert len(y) == len(x)
    assert np.argmax(abs(y)) == len(y) - 1
    assert y[-1] > 0.1


def test_gain_targets_and_cap():
    x = fixture_signal()
    assert abs(sound.process(x, "peak12")).max() == pytest.approx(10 ** (-12 / 20))
    assert abs(sound.process(x, "peak6_cap12")).max() == pytest.approx(
        abs(x).max() * 10 ** (12 / 20)
    )
    loud = fixture_signal() * 40
    assert np.array_equal(sound.process(loud, "peak6"), loud)


def test_adaptive_abstains_for_stationary_noise():
    rng = np.random.default_rng(12)
    x = rng.normal(0, 0.001, 16000)
    for name in ("adaptive_quiet", "adaptive_speech", "adaptive_rms"):
        assert np.array_equal(sound.process(x, name), x)


def test_low_cut_reduces_low_frequency_without_equal_high_frequency_loss():
    t = np.arange(32000) / sound.RATE
    low = np.sin(t * 2 * np.pi * 20) * 0.01
    high = np.sin(t * 2 * np.pi * 1000) * 0.01
    ylow = sound._highpass(low, 100)[1024:-1024]
    yhigh = sound._highpass(high, 100)[1024:-1024]
    assert np.std(ylow) < np.std(low) * 0.1
    assert np.std(yhigh) > np.std(high) * 0.98


def test_spectral_gain_is_bounded_and_does_not_amplify_noise():
    x = np.random.default_rng(3).normal(0, 0.003, 32000)
    y = sound._denoise(x, 6)
    assert np.sqrt(np.mean(y * y)) < np.sqrt(np.mean(x * x))
    assert np.sqrt(np.mean(y * y)) > 10 ** (-6 / 20) * np.sqrt(np.mean(x * x)) * 0.99


@pytest.mark.parametrize("value", [np.array([[0.2]]), np.array([np.nan]), np.array([1.1])])
def test_rejects_bad_input(value):
    with pytest.raises(ValueError):
        sound.process(value, "raw")


def test_rejects_unknown_profile():
    with pytest.raises(ValueError):
        sound.process(np.zeros(12), "typo")
