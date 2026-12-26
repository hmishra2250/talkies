"""The local 4-bit Nano experiment's decoding and acoustic vocabulary check.

Loaded only by the isolated Nano worker after an explicit local weights override. The model
classes come from its existing mlx-audio runtime. No weights or runtime are installed here.
"""

from __future__ import annotations

from typing import Any

from . import own_words


class FastNano:
    def __init__(self, model: Any) -> None:
        import mlx.core as mx

        self.mx = mx
        self.model = model
        self.tokenizer = model._tokenizer
        self.prompt = model.prompt_tokens("en", "verbatim")
        self.eos = model.config.eos_token_id
        self.decoder = model.model["decoder"]
        self.dtype = model.model["encoder"].subsampler.layers[0].weight.dtype

    def encode(self, samples: Any) -> tuple[Any, Any]:
        mx, model = self.mx, self.model
        features, lengths = model._frontend(
            [model._frontend._normalize_waveform(mx.array(samples))]
        )
        encoder = model.model["encoder"]
        hidden, lengths = encoder.subsampler(features.astype(self.dtype), lengths)
        valid = mx.arange(hidden.shape[1])[None, :] < lengths[:, None]
        for layer in encoder.layers:
            hidden = layer(hidden, valid)
        return self.decoder.proj(encoder.out_norm(hidden)), valid

    def write(self, memory: Any, valid: Any, *, most: int = 448) -> list[int]:
        mx, model = self.mx, self.model
        cache = model.make_cache()

        def step(tokens: Any) -> Any:
            return mx.argmax(model.decode(tokens, memory, valid, cache)[:, -1], axis=-1)

        token = step(mx.array([self.prompt]))
        mx.async_eval(token)
        written = []
        while len(written) < most:
            following = step(token[:, None])
            mx.async_eval(following)
            value = int(token.item())
            if value == self.eos:
                break
            written.append(value)
            token = following
        return written

    def text(self, samples: Any, words: tuple[str, ...] = ()) -> str:
        memory, valid = self.encode(samples)
        text = self.tokenizer.decode(self.write(memory, valid), skip_special_tokens=True).strip()
        return self.check(text, memory, valid, words) if words and text else text

    def check(self, text: str, memory: Any, valid: Any, words: tuple[str, ...]) -> str:
        import numpy as np

        mx, model = self.mx, self.model
        heard = text.split()
        places = own_words.places(heard, words)
        if not places:
            return text

        def tokens(text: str) -> list[int]:
            return self.tokenizer.encode(text, add_special_tokens=False).ids

        rows, questions = [], []
        for place in places:
            before = heard[: place.at]
            after = heard[place.at + place.size : place.at + place.size + own_words.AFTER]
            original = tokens(" ".join([*before, place.heard, *after]))
            own = len(rows)
            rows.append(original)
            alternatives = []
            for score, word in place.near:
                new = own_words._with_marks(place.heard, word)
                candidate = tokens(" ".join([*before, new, *after]))
                same = next(
                    (
                        i
                        for i, (a, b) in enumerate(zip(original, candidate, strict=False))
                        if a != b
                    ),
                    min(len(original), len(candidate)),
                )
                alternatives.append((score, word, new, len(rows), same, max(1, len(tokens(word)))))
                rows.append(candidate)
            questions.append((place, own, alternatives))
        longest, prompt_length = max(map(len, rows)), len(self.prompt)
        ids = mx.array([self.prompt + row + [self.eos] * (longest - len(row)) for row in rows])
        probabilities = []
        for first in range(0, len(rows), 8):
            batch = ids[first : first + 8]
            size = batch.shape[0]
            logits = model.decode(
                batch[:, :-1],
                mx.repeat(memory, size, 0),
                mx.repeat(valid, size, 0),
                model.make_cache(),
            )[:, prompt_length - 1 :]
            logits = logits.astype(mx.float32)
            scores = mx.take_along_axis(logits, batch[:, prompt_length:, None], -1)[
                ..., 0
            ] - mx.logsumexp(logits, -1)
            probabilities.append(np.array(scores))
        probabilities = np.concatenate(probabilities)
        fits = []
        for place, own, alternatives in questions:
            for score, word, new, row, same, count in alternatives:
                spare = (
                    probabilities[row][same : len(rows[row])].sum()
                    - probabilities[own][same : len(rows[own])].sum()
                ) / count + own_words._allowed(heard, place, score, word, factor=0.7)
                fits.append((float(spare), place, new))
        chosen = []
        for spare, place, new in sorted(fits, key=lambda fit: -fit[0]):
            if spare >= 0 and all(
                place.at + place.size <= other.at or other.at + other.size <= place.at
                for other, _ in chosen
            ):
                chosen.append((place, new))
        for place, new in sorted(chosen, key=lambda fit: -fit[0].at):
            heard[place.at : place.at + place.size] = [new]
        return " ".join(heard)
