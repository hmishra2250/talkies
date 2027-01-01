"use strict";

/* ---------- formatting ---------- */

// Said of a write-up whose meeting has changed since, as in its Markdown note (notefile.py).
const OUT_OF_DATE = "Summary written before the transcript, a name or the notes changed";

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function fmt(n) {
  return Number(n || 0).toLocaleString();
}

function fmtPct(v) {
  return `${Number(v).toLocaleString(undefined, { maximumFractionDigits: 1 })}%`;
}

// In the set if it wasn't, out of it if it was.
function flip(set, value) {
  if (!set.delete(value)) set.add(value);
}

function plural(n, word) {
  return Number(n) === 1 ? word : `${word}s`;
}

function fmtMin(minutes) {
  const m = Math.round(Number(minutes) || 0);
  if (m >= 60) return `${Math.floor(m / 60)} h ${m % 60} min`;
  return `${m} min`;
}

function fmtDur(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function compact(text) {
  return String(text || "").replace(/\s+/g, " ").trim();
}

// A text in a line of a list: a Markdown heading, as cue words are pasted, reads "Goal: ...".
const inLine = (text) => compact(String(text || "").replace(/^#{1,6} +(.+)$/gm, "$1:"));

function tidyPath(path) {
  return path.replace(/^\/(Users|home)\/[^/]+/, "~");
}

function parseDay(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

function shortDay(iso) {
  return parseDay(iso).toLocaleDateString(undefined, { weekday: "narrow" });
}

function dayMonth(iso) {
  return parseDay(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function dayLabel(value, today = new Date()) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Earlier";
  const start = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((start(today) - start(date)) / 86400000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return date.toLocaleDateString(undefined, { weekday: "long" });
  const sameYear = date.getFullYear() === today.getFullYear();
  return date.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", ...(sameYear ? {} : { year: "numeric" }) });
}

function timeLabel(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

// "Today at 21:12", "Yesterday at 16:29", "Monday at 9:02": the reading pane's time.
function whenLong(value) {
  const time = timeLabel(value);
  return time ? `${dayLabel(value)} at ${time}` : dayLabel(value);
}

// A row's time column outside History's day groups: the time today, else the day.
function shortWhen(value) {
  const label = dayLabel(value);
  if (label === "Today") return timeLabel(value);
  if (label === "Yesterday") return label;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return label;
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

// Lengths in the reading pane: "7 s", "2 min 4 s", "1 h 12 min".
function fmtSeconds(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min${s % 60 ? ` ${s % 60} s` : ""}`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

// A model's short name for the pane: "parakeet-tdt-0.6b-v3" reads as "Parakeet v3".
function modelName(model) {
  const value = String(model || "");
  if (/^qwen3-asr/i.test(value)) return "Qwen3-ASR";
  if (/^cohere-transcribe-2\.0-nano-gguf$/i.test(value)) return "Cohere Nano · native 4-bit";
  if (/^cohere-transcribe-2\.0-nano-4bit$/i.test(value)) return "Cohere Nano 4-bit";
  if (/^cohere-transcribe-2\.0-4bit$/i.test(value)) return "Cohere Large 4-bit";
  if (/^cohere-transcribe-2\.0-nano$/i.test(value)) return "Cohere Nano";
  if (/^parakeet/i.test(value)) {
    const version = value.match(/-v(\d+)$/i);
    return version ? `Parakeet v${version[1]}` : "Parakeet";
  }
  if (/whisper|small|medium|large|base|tiny/i.test(value)) return `Whisper ${value.replace(/^whisper:/i, "")}`;
  return value;
}

function debounce(callback, delay) {
  let timer = null;
  return (...args) => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => callback(...args), delay);
  };
}

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}
