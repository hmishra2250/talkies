"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { performance } = require("node:perf_hooks");
const { loadModel, transcribe } = require("./engine.js");

function readPCM(file) {
  const wav = fs.readFileSync(file);
  assert.equal(wav.toString("ascii", 0, 4), "RIFF");
  assert.equal(wav.toString("ascii", 8, 12), "WAVE");
  let format = null, data = null;
  for (let p = 12; p + 8 <= wav.length;) {
    const length = wav.readUInt32LE(p + 4);
    assert.ok(p + 8 + length <= wav.length, "WAV chunk is complete");
    const name = wav.toString("ascii", p, p + 4);
    if (name === "fmt ") {
      assert.ok(length >= 16);
      format = { encoding: wav.readUInt16LE(p + 8), channels: wav.readUInt16LE(p + 10),
        rate: wav.readUInt32LE(p + 12), bits: wav.readUInt16LE(p + 22) };
    }
    if (name === "data") data = wav.subarray(p + 8, p + 8 + length);
    p += 8 + length + (length & 1);
  }
  assert.deepEqual(format, { encoding: 1, channels: 1, rate: 16000, bits: 16 });
  assert.ok(data && data.length > 32000 && !(data.length & 1));
  const pcm = new Int16Array(data.length / 2);
  for (let i = 0; i < pcm.length; i++) pcm[i] = data.readInt16LE(i * 2);
  return pcm;
}

async function main() {
  const assets = path.resolve(__dirname, "../android/app/src/main/assets/asr");
  const wasm = new Uint8Array(fs.readFileSync(path.join(assets, "tiny.wasm")));
  const model = new Uint8Array(fs.readFileSync(path.join(assets, "model.tzf")));
  const module = await WebAssembly.compile(wasm);
  assert.deepEqual(WebAssembly.Module.imports(module), [], "No host or network imports");
  assert.throws(() => transcribe(new Int16Array(32)), /not loaded/);
  await assert.rejects(loadModel(wasm, model, "xx"), /Choose/);
  await assert.rejects(loadModel(wasm, [1, 2]), /byte arrays/);
  await assert.rejects(loadModel(wasm, new Uint8Array([1, 2, 3])), /header|recognizer|model|magic|short/i);
  const started = performance.now();
  const loading = loadModel(wasm, model, "en");
  await assert.rejects(loadModel(wasm, model, "ru"), /already running/);
  await loading;
  assert.throws(() => transcribe(new Float32Array(8)), /16-bit/);
  assert.throws(() => transcribe(new Int16Array()), /segments/);
  assert.throws(() => transcribe(new Int16Array(480001)), /segments/);
  assert.equal(transcribe(new Int16Array(16000)), "", "Silence produces no invented words");
  let text = "", speechMs = null;
  if (process.argv[2]) {
    const samples = readPCM(process.argv[2]);
    const before = performance.now();
    for (let p = 0; p < samples.length; p += 480000) {
      const part = transcribe(samples.subarray(p, p + 480000));
      if (part) text += (text ? " " : "") + part;
    }
    speechMs = performance.now() - before;
    assert.ok(text.length > 40, "Supplied speech produces a useful draft");
    assert.equal(transcribe(new Int16Array(16000)), "", "A new session cannot retain earlier speech");
  }
  console.log(JSON.stringify({ passed: true, hostImports: 0, totalMs: Math.round(performance.now() - started),
    speechMs: speechMs === null ? null : Math.round(speechMs), text }, null, 2));
}
main().catch(error => { console.error(error); process.exitCode = 1; });
