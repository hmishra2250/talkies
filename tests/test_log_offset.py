"""The new v3 frontend is opt-in and isolates only the pre-log addition."""

import numpy as np
import pytest

from talkies import parakeet
from talkies.config import TranscriptionConfig, load_config


@pytest.mark.parametrize(
    "mlx,model,flag,active",
    [
        (True, parakeet.DEFAULT, False, False),
        (True, parakeet.DEFAULT, "true", False),
        (True, parakeet.PREVIOUS, True, False),
        (False, parakeet.DEFAULT, True, False),
        (True, parakeet.DEFAULT, True, True),
    ],
)
def test_opt_in(mlx, model, flag, active, monkeypatch):
    monkeypatch.setattr(parakeet, "use_mlx", lambda: mlx)
    config = TranscriptionConfig(model=model, experimental_v3_log_offset=flag)
    engine = parakeet.ParakeetTranscriber(config)
    assert engine._small_offset is active
    assert ("experimental_log_offset" in engine.runtime_identity()) == active


def test_explicit_setting(tmp_path):
    f = tmp_path / "config.toml"
    assert not load_config(f).transcription.experimental_v3_log_offset
    f.write_text("[transcription]\nexperimental_v3_log_offset = true\n")
    assert load_config(f).transcription.experimental_v3_log_offset is True


def test_real_v3_frontend_parity_and_silence():
    mx = pytest.importorskip("mlx.core")
    audio = pytest.importorskip("parakeet_mlx.audio")
    cfg = audio.PreprocessArgs(
        sample_rate=16000,
        normalize="per_feature",
        window_size=0.025,
        window_stride=0.01,
        window="hann",
        features=128,
        n_fft=512,
        dither=1e-5,
    )
    for level in (0, 0.001, 0.1):
        x = mx.array(np.random.default_rng(19).normal(0, level, 23981).astype(np.float32))
        stock = np.asarray(audio.get_logmel(x, cfg))
        np.testing.assert_allclose(parakeet._v3_logmel(x, cfg, offset=1e-5), stock, atol=1e-5)
        test = np.asarray(parakeet._v3_logmel(x, cfg))
        assert np.isfinite(test).all() and test.shape == stock.shape
        if level:
            assert not np.array_equal(stock, test)
