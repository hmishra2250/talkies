"""Optional speech experiments stay explicit and refresh local capabilities without downloads."""

from __future__ import annotations

import pytest
from test_web_app import NODE, run_page
from test_web_settings import PAGE

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


@pytest.mark.parametrize("shell", ["?shell=native", "?shell=gnome&skin=gnome"])
def test_native_language_beta_is_discoverable_before_choosing_nano(tmp_path, shell):
    result = run_page(
        tmp_path,
        PAGE
        + """
S.settings.switches.native_language_beta = false;
S.settings.switches.stable_live_words = false;
await loadSpeech();
const native = () => speechRows(S.speech, S.service, "").join("");
const before = native();
S.speech.models = S.speech.models.filter(m => m.value !== "cohere-transcribe-2.0-nano-gguf");
const unavailable = native();
S.settings.switches.native_language_beta = true;
const recovery = native();
return { before, unavailable, recovery, requests: H.requests.filter(r => r.method === "POST") };
""",
        search=shell,
    )
    assert 'data-row="native_language_beta"' in result["before"]
    assert 'aria-checked="false"' in result["before"]
    assert "German, French, Spanish, Italian, Portuguese, Dutch and Polish" in result["before"]
    assert "Choose a language and native Nano explicitly" in result["before"]
    assert 'data-row="native_language_beta"' not in result["unavailable"]
    assert 'data-row="native_language_beta"' in result["recovery"]
    assert result["requests"] == []


@pytest.mark.parametrize("shell", ["?shell=native", "?shell=gnome&skin=gnome"])
def test_language_beta_refreshes_choices_preserves_selection_and_never_downloads(tmp_path, shell):
    result = run_page(
        tmp_path,
        PAGE
        + """
S.page = "settings";
S.settings.switches.native_language_beta = false;
const savedSpeech = H.routes["/api/speech"];
H.routes["/api/speech"] = () => ({ ...savedSpeech(), models: [
  { value: "auto", label: "Automatic", speaks: true },
  { value: "cohere-transcribe-2.0-nano-gguf", label: "Native Nano",
    speaks: S.settings.switches.native_language_beta }
] });
await loadSpeech();
const before = S.speech.models[1].speaks;
S.speechPending = { key: "model", value: "whisper:small" };
const started = H.requests.length;
const button = { dataset: { key: "native_language_beta" },
  setAttribute: () => {}, getAttribute: () => "false" };
await setOption(button);
const enabled = S.speech.models[1].speaks;
await setOption(button, "native_language_beta", false);
return { before, enabled, disabled: S.speech.models[1].speaks,
  model: S.speech.model, language: S.speech.language, pending: S.speechPending,
  posts: H.requests.slice(started).filter(r => r.method === "POST").map(r => [r.path, r.body]) };
""",
        search=shell,
    )
    assert result["before"] is False
    assert result["enabled"] is True
    assert result["disabled"] is False
    assert result["model"] == "auto"
    assert result["language"] == "en"
    assert result["pending"] == {"key": "model", "value": "whisper:small"}
    assert result["posts"] == [
        ["/api/options", {"key": "native_language_beta", "value": True}],
        ["/api/options", {"key": "native_language_beta", "value": False}],
    ]


@pytest.mark.parametrize(
    "shell,offered", [("?shell=native", True), ("?shell=gnome&skin=gnome", False)]
)
def test_stable_preview_explains_dependencies_and_stays_mac_only(tmp_path, shell, offered):
    result = run_page(
        tmp_path,
        PAGE
        + """
S.settings.switches.stable_live_words = false;
S.settings.switches.streaming_dictation = false;
S.settings.switches.live_words = false;
const html = switchRows(S.settings.switches, "dictate").join("");
return { html, posts: H.requests.filter(r => r.method === "POST") };
""",
        search=shell,
    )
    assert ('data-row="stable_live_words"' in result["html"]) is offered
    if offered:
        assert "0.4 seconds" in result["html"]
        assert "Needs Shows words as you speak and streaming live words" in result["html"]
        assert 'data-key="stable_live_words" aria-label="Steadier live words"' in result["html"]
    assert result["posts"] == []


@pytest.mark.parametrize("key", ["native_language_beta", "stable_live_words"])
def test_experimental_switch_refusal_restores_control_and_keeps_old_capabilities(tmp_path, key):
    result = run_page(
        tmp_path,
        PAGE
        + f"const key = {key!r};"
        + """
S.settings.switches[key] = false;
await loadSpeech();
const before = S.speech;
const spoken = [];
showToast = (text, tone) => spoken.push({text, tone});
H.routes["/api/options"] = () => ({ ok: false, error: "Recording is finishing; try again" });
const checked = [];
const button = { dataset: { key }, setAttribute: (name, value) => checked.push(value),
  getAttribute: () => "false" };
await setOption(button);
return { checked, saved: S.settings.switches[key], sameSpeech: S.speech === before, spoken };
""",
    )
    assert result == {
        "checked": ["true", "false"],
        "saved": False,
        "sameSpeech": True,
        "spoken": [{"text": "Recording is finishing; try again", "tone": "error"}],
    }
