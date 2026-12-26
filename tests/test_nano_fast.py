"""An explicit local Nano model can use the lab reader without changing stock Nano."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import numpy as np
import pytest

from talkies import nano, nano_fast, nano_worker, own_words
from talkies.config import TranscriptionConfig

CONFIG = {
    "model_type": "cohere_asr_v2",
    "quantization": {"bits": 4},
    "encoder_config": {"num_hidden_layers": 24},
    "decoder_config": {"num_hidden_layers": 4},
}


def test_only_explicit_local_four_bit_nano_uses_fast_reader(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(CONFIG))
    assert not nano.local_fast(tmp_path)
    monkeypatch.setenv("TALKIES_NANO_MODEL", str(tmp_path))
    assert nano.local_fast(tmp_path)
    for config in [
        {},
        [],
        {**CONFIG, "quantization": {"bits": 8}},
        {**CONFIG, "decoder_config": {"num_hidden_layers": 8}},
    ]:
        path.write_text(json.dumps(config))
        assert not nano.local_fast(tmp_path)
    path.write_text("not JSON")
    assert not nano.local_fast(tmp_path)


@pytest.mark.parametrize("fast", [False, True])
def test_selected_vocabulary_is_sent_only_to_fast_worker(monkeypatch, fast):
    engine = nano.NanoTranscriber(TranscriptionConfig(model=nano.MODEL, language="en"))
    engine._process = SimpleNamespace(poll=lambda: None)
    engine._ready = {"fast": fast}
    requests = []

    def reply(process, timeout, request):
        header, _data = request.split(b"\n", 1)
        requests.append(json.loads(header))
        return {"text": "Friday works.", "peak_bytes": 100}

    monkeypatch.setattr(engine, "_reply", reply)
    with own_words.listening_for(["Plimsy"]):
        assert engine._recognise(np.zeros(10, np.float32)) == "Friday works."
    with own_words.listening_for(["Othername"]):
        engine._recognise(np.zeros(10, np.float32))
    assert [r.get("words") for r in requests] == (
        [["Plimsy"], ["Othername"]] if fast else [None, None]
    )
    assert engine.runtime_identity()["precision"] == ("4bit" if fast else "bfloat16")


def test_fast_protocol_passes_each_requests_words_without_keeping_them():
    class Reader:
        seen = []

        def text(self, samples, words):
            self.seen.append(words)
            return "done"

    class Model:
        fast = Reader()
        released = 0

        def release(self):
            self.released += 1

        def peak(self):
            return 100

    request = io.BytesIO()
    for words in [["Plimsy"], [], "invalid"]:
        request.write(
            (json.dumps({"op": "transcribe", "samples": 2, "words": words}) + "\n").encode()
        )
        request.write(np.zeros(2, "<f4").tobytes())
    request.seek(0)
    model, replies = Model(), io.StringIO()
    nano_worker.serve(model, request, replies)
    assert model.fast.seen == [("Plimsy",), ()]
    assert model.released == 3
    assert "not a list" in replies.getvalue()
    assert "Plimsy" not in replies.getvalue()


def test_fast_greedy_loop_stops_at_eos_and_obeys_limit():
    reader = nano_fast.FastNano.__new__(nano_fast.FastNano)
    reader.mx = SimpleNamespace(array=np.array, argmax=np.argmax, async_eval=lambda *_: None)
    reader.prompt = [1, 2]
    reader.eos = 3

    class Model:
        def make_cache(self):
            return []

        def decode(self, tokens, memory, valid, cache):
            token = [5, 6, 3, 7][min(len(cache), 3)]
            cache.append(token)
            logits = np.zeros((1, 1, 8))
            logits[0, 0, token] = 1
            return logits

    reader.model = Model()
    assert reader.write(None, None) == [5, 6]
    assert reader.write(None, None, most=1) == [5]


def test_name_factor_does_not_change_the_stock_guards():
    heard = ["Use", "superbase", "today"]
    place = own_words.Place(at=1, size=1, heard="superbase", near=((0.9, "Supabase"),))
    stock = own_words._allowed(heard, place, 0.9, "Supabase")
    conservative = own_words._allowed(heard, place, 0.9, "Supabase", factor=0.7)
    assert stock - conservative == pytest.approx(0.3 * own_words.NO_WORD)
    assert own_words._allowed(heard, place, 0.9, "Supabase") == stock


def test_no_near_name_preserves_text_and_never_calls_decoder():
    reader = nano_fast.FastNano.__new__(nano_fast.FastNano)
    reader.mx = SimpleNamespace()
    reader.model = None
    assert reader.check("Friday works.", None, None, ("Zqkxname",)) == "Friday works."


def test_name_scores_can_accept_and_reject_without_changing_global_guards(monkeypatch):
    reader = nano_fast.FastNano.__new__(nano_fast.FastNano)
    reader.prompt, reader.eos = [1], 0
    reader.mx = SimpleNamespace(
        array=np.array,
        repeat=np.repeat,
        float32=np.float32,
        take_along_axis=np.take_along_axis,
        logsumexp=lambda array, axis: np.log(np.exp(array).sum(axis=axis)),
    )
    reader.tokenizer = SimpleNamespace(
        encode=lambda text, **_: SimpleNamespace(ids=list(text.encode()))
    )

    class Model:
        def make_cache(self):
            return []

        def decode(self, tokens, memory, valid, cache):
            return np.zeros((*tokens.shape, 128), np.float32)

    reader.model = Model()
    place = own_words.Place(
        at=1, size=1, heard="superbase", near=((0.9, "Supabase"), (0.8, "Subspace"))
    )
    monkeypatch.setattr(own_words, "places", lambda *_: [place])
    calls = []

    def allowed(*args, factor=1):
        calls.append(factor)
        return 0

    monkeypatch.setattr(own_words, "_allowed", allowed)
    assert (
        reader.check("Use superbase today", np.zeros((1, 1, 1)), np.ones((1, 1)), ("Supabase",))
        == "Use Supabase today"
    )
    assert calls == [0.7, 0.7]
    monkeypatch.setattr(own_words, "_allowed", lambda *args, **kwargs: -1000)
    assert (
        reader.check("Use superbase today", np.zeros((1, 1, 1)), np.ones((1, 1)), ("Supabase",))
        == "Use superbase today"
    )
