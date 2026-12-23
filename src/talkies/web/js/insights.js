"use strict";

/* Insights: for the curious */

function insightsPage() {
  const data = S.insights.get(S.insightDays);
  if (!data) return `<p class="empty">Loading…</p>`;
  const title =
    S.insightDays === 7 ? "this week" : S.insightDays === 30 ? "this month" : "since you started";
  const daily = data.daily;
  const pace = data.weekly.map((w) => w.wpm).filter((v) => v);
  const fixes = data.weekly.map((w) => w.fixed_pct).filter((v) => v !== null && v !== undefined);
  const apps = data.apps;
  const maxApp = Math.max(1, ...apps.map((a) => a.words));
  const maxHour = Math.max(1, ...data.hours.flat());
  const lastFix = fixes.length ? fixes[fixes.length - 1] : null;
  const typing = data.typing_wpm || TYPING_WPM;
  // Time saved: each dictation typed at the user's typing speed against the time it took to say.
  const lead = data.wpm
    ? `Dictating at ${data.wpm} wpm saved about ${fmtMin(data.saved_minutes)} over typing at ${typing} wpm.`
    : `Time saved shows here once you’ve dictated, against typing at ${typing} wpm.`;
  const streak = data.streak;
  const numbers = [
    [plural(data.dictations, "Dictation"), fmt(data.dictations), ""],
    ["Average pace", data.wpm ? `${data.wpm} wpm` : "–", data.previous_wpm && data.wpm > data.previous_wpm ? `Up from ${data.previous_wpm} wpm` : ""],
    ["Time saved", fmtMin(data.saved_minutes), `Each dictation against typing it at ${typing} wpm`],
    streak ? ["Day streak", `${streak.current} ${plural(streak.current, "day")}`, streak.longest > streak.current ? `Your best is ${streak.longest}` : ""] : null,
    ["Dictations you fixed", lastFix === null ? "–" : fmtPct(lastFix), fixes.length > 1 ? `Was ${fmtPct(fixes[0])}` : ""],
  ].filter(Boolean);
  return `
    <div class="head"><div><h2 class="big">${fmt(data.words)} ${plural(data.words, "word")} ${title}</h2>
      <p class="lead">${esc(lead)}</p></div>${mac() ? "" : rangeTool(toolSpec())}</div>
    <div class="sh"><h2>Words per day</h2><span class="aside">Last 30 days</span></div>
    ${chart(daily, 0)}
    <div class="two">
      <div><div class="sh"><h2>Speaking pace</h2><span class="aside">${pace.length} ${plural(pace.length, "week")}</span></div><div class="grp pad">
        ${pace.length > 1 ? spark(pace, `${pace[0]} wpm`, `${pace[pace.length - 1]} wpm`) : '<p class="dim">Shows up after two weeks of dictation.</p>'}</div></div>
      <div><div class="sh"><h2>Fixes needed</h2><span class="aside">Dictations you edited</span></div><div class="grp pad">
        ${fixes.length > 1 ? spark(fixes, `${fmtPct(fixes[0])} then`, `${fmtPct(fixes[fixes.length - 1])} now`) : '<p class="dim">Shows up after two weeks of dictation.</p>'}</div></div>
    </div>
    <div class="two">
      <div><div class="sh"><h2>Where you dictate</h2></div><div class="grp pad hrows">
        ${
          apps.length
            ? apps
                .map(
                  (a) =>
                    `<div class="r"><span title="${esc(a.name)}">${esc(a.name)}</span><span><span class="bar" style="width:${(a.words / maxApp) * 100}%"></span></span><span class="v">${fmt(a.words)}</span></div>`,
                )
                .join("")
            : '<p class="dim">No dictations in this range.</p>'
        }</div></div>
      <div><div class="sh"><h2>When you talk</h2><span class="aside">Two-hour blocks</span></div><div class="grp pad">
        <div class="hgrid">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
          .map(
            (day, di) =>
              `<span>${day}</span>${data.hours[di]
                .map((v, hi) => {
                  const pct = v ? Math.round((v / maxHour) * 86) + 10 : 4;
                  return `<i title="${day} ${hi * 2}:00 to ${hi * 2 + 2}:00: ${fmt(v)} ${plural(v, "word")}" style="background:color-mix(in srgb,var(--barNow) ${pct}%,var(--grp))"></i>`;
                })
                .join("")}`,
          )
          .join("")}<span></span>${Array.from({ length: 12 }, (_, i) => `<span>${i % 2 ? "" : i * 2}</span>`).join("")}</div></div></div>
    </div>
    <div class="sh"><h2>In numbers</h2></div>
    <div class="grp">${numbers
      .map(([label, value, detail]) => `<div class="fr"><span><b>${esc(label)}</b>${detail ? `<span class="s">${esc(detail)}</span>` : ""}</span><span class="v">${esc(value)}</span></div>`)
      .join("")}${optionRows(S.settings?.options || {}, ["typing_wpm"]).join("")}</div>
    <p class="note">Calculated on ${where()} from your history.</p>`;
}
