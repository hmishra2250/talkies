/* Talkies private draft. Runtime and model stay on this device. */
(function (scope) {
  "use strict";
  let api = null;
  let active = false;
  let languageID = 0;
  const decoder = new TextDecoder("utf-8", { fatal: true });

  function readResult() {
    return decoder.decode(new Uint8Array(api.memory.buffer,
      api.mobile_result_ptr(), api.mobile_result_len()));
  }

  function allocate(bytes) {
    const pointer = api.mobile_alloc(bytes.byteLength);
    if (!pointer) throw new Error("Not enough memory to prepare the draft");
    new Uint8Array(api.memory.buffer, pointer, bytes.byteLength).set(bytes);
    return pointer;
  }

  async function loadModel(wasmBytes, modelBytes, language = "en") {
    const languages = { en: 0, ru: 1, uk: 2 };
    if (!Object.prototype.hasOwnProperty.call(languages, language))
      throw new RangeError("Choose English, Russian or Ukrainian for the draft");
    if (active) throw new Error("A draft is already running");
    if (!(wasmBytes instanceof Uint8Array) || !(modelBytes instanceof Uint8Array))
      throw new TypeError("The speech runtime and model must be byte arrays");
    active = true;
    languageID = languages[language];
    try {
      api = null;
      const module = await WebAssembly.compile(wasmBytes);
      if (WebAssembly.Module.imports(module).length)
        throw new Error("The offline speech runtime has unexpected imports");
      const instance = await WebAssembly.instantiate(module, {});
      api = instance.exports;
      const pointer = allocate(modelBytes);
      try {
        if (!api.mobile_load(pointer, modelBytes.byteLength)) throw new Error(readResult());
      } finally { api.mobile_free(pointer, modelBytes.byteLength); }
    } catch (error) {
      api = null;
      throw error;
    } finally { active = false; }
  }

  function transcribe(pcm) {
    if (!api) throw new Error("The speech model has not loaded");
    if (active) throw new Error("A draft is already running");
    if (!(pcm instanceof Int16Array)) throw new TypeError("Expected 16-bit mono PCM audio");
    if (pcm.length === 0 || pcm.length > 30 * 16000)
      throw new RangeError("Use audio segments between one sample and 30 seconds at 16 kHz");
    active = true;
    let pointer = 0;
    try {
      const bytes = new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength);
      pointer = allocate(bytes);
      if (!api.mobile_transcribe(pointer, pcm.length, languageID)) throw new Error(readResult());
      return readResult();
    } finally {
      if (pointer) api.mobile_free(pointer, pcm.byteLength);
      active = false;
    }
  }

  scope.loadModel = loadModel;
  scope.transcribe = transcribe;
  if (typeof module !== "undefined" && module.exports)
    module.exports = { loadModel, transcribe };
})(typeof globalThis !== "undefined" ? globalThis : this);
