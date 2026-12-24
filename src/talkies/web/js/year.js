"use strict";

/* A year of talking (year.py) as one picture: every day a bar of a sound wave, as tall as what
   was said that day. The picture on the page is the one that is saved. It is drawn here and goes
   nowhere; what names an app or a day is left off it until it is asked for. */

const YEAR_W = 1200;
const YEAR_H = 1500;
const YEAR_FINE = 2; // dots to each of these: a year is 365 bars side by side
const YEAR_LOOKS = {
  light: { bg: "#f0eee9", glow: ["#a9dcdb", "#ddf0ee", "#eed3bd"], ink: "#182324", soft: "#46524f", bar: "#0f7377", quiet: "rgba(15, 115, 119, 0.32)" },
  dark: { bg: "#101a1b", glow: ["#2a7a7f", "#1e4c51", "#5a3a2c"], ink: "#f0eee9", soft: "#cdd6d4", bar: "#85ced1", quiet: "rgba(133, 206, 209, 0.36)" },
};

async function loadYear() {
  const { which } = S.year;
  const [data] = await Promise.all([
    getJson(`/api/year${which ? `?year=${which}` : ""}`),
    loadLeft(),
    document.fonts?.load("700 80px 'Funnel Display'"),
    document.fonts?.load("500 30px 'Atkinson Hyperlegible Next'"),
  ].filter(Boolean));
  if (S.year.which === which) S.year = { ...S.year, data };
}

async function turnYear(which) {
  S.year = { ...S.year, which };
  await load("year");
}

const yearDay = (iso) => dayDate(iso).toLocaleDateString(undefined, { month: "long", day: "numeric" });
const yearHour = (hour) => new Date(2026, 0, 1, hour).toLocaleTimeString(undefined, { hour: "numeric" });
const yearHours = (minutes) => (minutes >= 90 ? `${fmt(Math.round(minutes / 60))} hours` : `${fmt(Math.round(minutes))} ${plural(Math.round(minutes), "minute")}`);

function yearTitle(data) {
  return data.few ? "Your first weeks" : `Your ${data.year}`;
}

const yearPicTitle = (data) => (data.few ? "My first weeks, out loud" : `My ${data.year}, out loud`);

// What can stand on the picture: [key, number, words beside it, whether it is on it to begin with,
// and its words on the picture, which speaks as its owner, where they differ].
// Only what there is: no zeros, and nothing that would say "0 hours saved" to a slow talker.
function yearFacts(data) {
  return [
    data.days_used > 1 && ["days", fmt(data.days_used), "days you talked", true, "days I talked"],
    data.wpm && ["pace", fmt(data.wpm), "words a minute", true],
    data.saved_minutes >= 10 && ["saved", yearHours(data.saved_minutes), `saved over typing at ${data.typing_wpm} words a minute`, true],
    data.meetings && ["meetings", fmt(data.meetings), `${plural(data.meetings, "meeting")} written down`, true],
    data.hour !== null && ["hour", `${yearHour(data.hour)}`, "when you talk most", false, "when I talk most"],
    data.busiest && ["busiest", yearDay(data.busiest.day), `your fullest day, ${fmt(data.busiest.words)} words`, false, `my fullest day, ${fmt(data.busiest.words)} words`],
    data.longest?.words >= 60 && ["longest", `${fmt(data.longest.words)} words`, "the most you said in one go", false, "the most I said in one go"],
    data.app && ["app", data.app, "where most of it went", false],
  ].filter(Boolean);
}

const yearShown = (data) => yearFacts(data).filter(([key, , , on]) => S.year.facts[key] ?? on);

function yearWords(data) {
  const facts = yearShown(data).map(([, number, words, , mine]) => `${number}, ${mine || words}`);
  return `${yearPicTitle(data)}: ${fmt(data.words)} ${plural(data.words, "word")} said out loud. ${facts.join(". ")}`;
}

/* The page */

function yearPage() {
  return `<div data-region="year-head"></div><div class="year"><div class="year-pic" data-region="year-pic"></div>
    <div data-region="year-side"></div></div>`;
}

function mountYear() {
  nodes.page.innerHTML = yearPage();
  updateYear();
}

function updateYear() {
  const { data } = S.year;
  if (!region("year-side")) return;
  if (!data) return paint("year-side", `<p class="dim">Counting…</p>`);
  if (!data.words) {
    paint("year-pic", "");
    paint("year-side", "");
    return paint("year-head", `<h2 class="big">Your ${data.year}</h2><p class="lead">Nothing said yet. This fills up as you dictate.</p>`);
  }
  if (!region("year-pic").firstElementChild) region("year-pic").innerHTML = `<canvas width="${YEAR_W * YEAR_FINE}" height="${YEAR_H * YEAR_FINE}" role="img"></canvas>`;
  const canvas = region("year-pic").firstElementChild;
  canvas.setAttribute("aria-label", yearWords(data));
  drawYear(canvas.getContext("2d"), data, S.year.look || (darkNow() ? "dark" : "light"));
  paint("year-head", yearHead(data));
  paint("year-side", yearSide(data));
}

const darkNow = () => window.matchMedia("(prefers-color-scheme: dark)").matches;

function yearHead(data) {
  const look = S.year.look || (darkNow() ? "dark" : "light");
  const span = data.first ? `${yearDay(data.first)} to ${data.over ? yearDay(data.last) : "today"}` : "";
  const years = data.years.length > 1 && data.years.length < 5
    ? seg("year-which", data.years.map((year) => [year, String(year)]), data.year, "flat") : "";
  return `<div class="day-head"><div><h2>${esc(yearTitle(data))}</h2><p>${esc(span)}</p></div>${years}${seg("year-look", [["light", "Light"], ["dark", "Dark"]], look, "flat")}<button type="button" class="btn pri" data-action="year-save" data-focus="year-save">Save picture</button></div>`;
}

function yearSide(data) {
  const facts = yearFacts(data).map(([key, number, words, on]) =>
    `<li><label><input type="checkbox" class="check" data-input="year-fact" data-key="${key}" data-focus="year-${key}" ${S.year.facts[key] ?? on ? "checked" : ""}><span><b>${esc(number)}</b> ${esc(words)}</span></label></li>`);
  return `<div class="day-up year-up"><h4>On the picture</h4><ul>${facts.join("")}</ul></div>
    <p class="note">Counted and drawn on ${esc(where())}. ${S.left?.since ? `<button type="button" class="link" data-page-link="left">${esc(leftSentence())}</button>` : ""}</p>`;
}

/* The picture */

function drawYear(c, data, look) {
  const k = YEAR_LOOKS[look];
  const left = 96;
  const wide = YEAR_W - 2 * left;
  c.setTransform(YEAR_FINE, 0, 0, YEAR_FINE, 0, 0);
  c.fillStyle = k.bg;
  c.fillRect(0, 0, YEAR_W, YEAR_H);
  [[0, 0, 900], [YEAR_W * 0.75, -100, 760], [YEAR_W, YEAR_H, 860]].forEach(([x, y, r], i) => {
    const glow = c.createRadialGradient(x, y, 0, x, y, r);
    glow.addColorStop(0, k.glow[i]);
    glow.addColorStop(1, `${k.glow[i]}00`);
    c.fillStyle = glow;
    c.fillRect(0, 0, YEAR_W, YEAR_H);
  });
  const text = (words, x, y, size, { weight = 500, disp = false, color = k.ink, max = wide } = {}) => {
    const family = disp ? '"Funnel Display"' : '"Atkinson Hyperlegible Next"';
    c.fillStyle = color;
    c.font = `${weight} ${size}px ${family}, system-ui, sans-serif`;
    while (c.measureText(words).width > max && size > 20) c.font = `${weight} ${(size -= 2)}px ${family}, system-ui, sans-serif`;
    c.fillText(words, x, y);
  };
  c.textBaseline = "alphabetic";
  c.textAlign = "left";
  text(yearPicTitle(data), left, 172, 46, { weight: 600 });
  text(fmt(data.words), left - 6, 372, 208, { weight: 700, disp: true });
  text(`${plural(data.words, "word")} said instead of typed`, left, 436, 38, { color: k.soft });
  drawWave(c, data, k, left, 690, wide, 170);
  const facts = yearShown(data);
  const column = wide / 2;
  const many = facts.length > 6; // four rows: closer, to leave the last line its place
  const room = many ? 104 : 146;
  facts.forEach(([, number, words, , mine], i) => {
    const x = left + (i % 2) * column;
    const y = (many ? 1016 : 1034) + Math.floor(i / 2) * room;
    text(number, x, y, many ? 50 : 58, { weight: 650, disp: true, max: column - 32 });
    text(mine || words, x, y + (many ? 34 : 40), many ? 25 : 27, { color: k.soft, max: column - 32 });
  });
  text("Counted by Talkies on my own computer", left, YEAR_H - 72, 26, { color: k.soft });
}

// Root of the words, not the words: one long day would flatten all the others to nothing.
function drawWave(c, data, k, left, middle, wide, tall) {
  const days = data.daily;
  const step = wide / Math.max(1, days.length);
  const dot = (value) => Math.round(value * YEAR_FINE) / YEAR_FINE;
  const bar = dot(Math.max(1.5, Math.min(18, step * 0.66), step * 0.24)); // a few days: broad bars
  const most = Math.sqrt(Math.max(1, ...days));
  let labelled = -100;
  days.forEach((words, i) => {
    const x = dot(left + i * step + (step - bar) / 2);
    const half = words ? Math.max(3, (Math.sqrt(words) / most) * tall) : 1.5;
    c.fillStyle = words ? k.bar : k.quiet;
    c.beginPath();
    c.roundRect(x, middle - half, bar, 2 * half, Math.min(bar, 2 * half) / 2);
    c.fill();
    const date = dayDate(shiftDay(data.first, i));
    const at = left + i * step;
    if ((i === 0 || date.getDate() === 1) && at - labelled > 64 && at < left + wide - 40) {
      labelled = at;
      c.fillStyle = k.soft;
      c.font = '500 24px "Atkinson Hyperlegible Next", system-ui, sans-serif';
      c.fillText(date.toLocaleDateString(undefined, { month: "short" }), at, middle + tall + 52);
    }
  });
}

function saveYear() {
  const { data } = S.year;
  const canvas = region("year-pic")?.firstElementChild;
  if (!data || !canvas) return;
  savePicture(`Talkies ${data.year}.png`, canvas);
}
