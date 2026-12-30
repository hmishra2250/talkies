"use strict";

/* Values worth checking against what was meant, without claiming to verify them. The scanner
   only finds spans in the supplied text. It never changes words, stores them or calls a service.
   JavaScript offsets are UTF-16, as are selection and text slicing in the window. */

const DETAILS_MAX_TEXT = 500000;
const DETAILS_MAX_MATCHES = 200;
const DETAIL_NUMBER_WORD = `(?:${"zero|oh|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion".replace(/\b[a-z]/g, (letter) => `[${letter.toUpperCase()}${letter}]`)})`;
const DETAIL_MERIDIEM = "[aApP]\\.?[mM]\\.?";
const DETAIL_ZONE = "(?:UTC|GMT|P[SD]?T|E[SD]?T|C[SD]?T|M[SD]?T|IST|CET|CEST|BST|[Pp]acific|[Ee]astern|[Cc]entral|[Mm]ountain)(?:[ \\t]+[Tt]ime)?";
const DETAIL_MONTH = "(?:January|February|March|April|May|June|July|August|September|October|November|December)";

// No capturing groups inside a rule. Each rule gets one group in the scanner. Specific forms
// precede broad numbers and names so an email, a date or an option is one useful selection.
const DETAIL_RULES = [
  ["Email address", "[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]{1,63}(?:\\.[A-Za-z0-9-]{1,63}){1,6}"],
  ["Web address", "(?:https?://|www\\.)[^\\s<>\"'`]{1,2048}"],
  ["Command", "(?<=`)(?:git|rg|grep|find|ls|cat|cd|cp|mv|rm|chmod|curl|ssh|scp|rsync|python[23]?|pip[23]?|uv|node|npm|npx|pnpm|yarn|bun|docker|kubectl|cargo|go|make|brew)(?:[ \\t]+[^`\\r\\n]{1,1000})(?=`)"],
  ["Time", `(?:0?[1-9]|1[0-2])(?:(?::|[ \\t]+)[0-5][0-9])?[ \\t]*${DETAIL_MERIDIEM}(?:[ \\t]+${DETAIL_ZONE})?`],
  ["Time", `(?:[01]?[0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?(?:[ \\t]+${DETAIL_ZONE})?`],
  ["Time", `${DETAIL_NUMBER_WORD}(?:[ \\t]+${DETAIL_NUMBER_WORD}){0,3}[ \\t]+${DETAIL_MERIDIEM}(?:[ \\t]+${DETAIL_ZONE})?`],
  ["Date", `${DETAIL_MONTH}[ \\t]+(?:[0-9]{1,2}(?:st|nd|rd|th)?|${DETAIL_NUMBER_WORD}(?:[ \\t]+${DETAIL_NUMBER_WORD})?)(?:,?[ \\t]+[0-9]{4})?`],
  ["Option", "--[A-Za-z][A-Za-z0-9-]{0,100}(?:=[^\\s<>\"'`]{1,200})?|-[A-Za-z]{1,5}"],
  ["File or code", "(?:~?/|\\.\\.?/|[A-Za-z]:\\\\)[^\\s<>\"'`,;!?]{1,300}|[A-Za-z0-9_.-]{1,80}(?:/[^/\\s<>\"'`,;!?]{1,100}){1,8}"],
  ["Number", "(?:\\+[1-9][0-9]{0,2}[ -])?(?:\\([0-9]{3}\\)|[0-9]{3})[ -][0-9]{3}[ -][0-9]{4}"],
  ["Number", "(?:[$€£¥₹][ \\t]*)?[+-]?[0-9][0-9,]{0,40}(?:[.:/-][0-9]{1,10}){0,8}(?:[ \\t]?(?:%|USD|EUR|GBP|INR|mmol/L|mg/dL|mm|cm|km|mL|ml|mg|kg|MB|GB|TB|KB|Hz|kHz|MHz|GHz|ms|seconds?|minutes?|hours?|kilograms?|milligrams?|inches|feet|degrees?|°[CF]?))?"],
  ["Spoken detail", "[A-Za-z0-9._+-]{1,64}(?:[ \\t]+(?:dash|underscore|dot|plus)[ \\t]+[A-Za-z0-9]{1,40}){0,5}[ \\t]+at[ \\t]+[A-Za-z0-9-]{1,63}(?:(?:\\.|[ \\t]+(?:dot|dash)[ \\t]+)[A-Za-z0-9-]{1,63}){1,8}"],
  ["Spoken detail", "[A-Za-z0-9]{1,40}(?:[ \\t]+(?:slash|underscore|dash|dot)[ \\t]+[A-Za-z0-9]{1,40}){1,12}"],
  ["Spoken detail", `${DETAIL_NUMBER_WORD}(?:[ \\t]+(?:(?:and|point)[ \\t]+)?${DETAIL_NUMBER_WORD}){1,12}(?:[ \\t]+(?:percent|dollars|pounds|euros|rupees))?|${DETAIL_NUMBER_WORD}[ \\t]+(?:percent|dollars|pounds|euros|rupees)`],
  ["Name or identifier", "(?:[A-Z][ .-]+){2,40}[A-Z]"],
  ["Name or identifier", "[vV][0-9]{1,4}(?:\\.[0-9]{1,4}){1,5}"],
  ["Name or identifier", "[A-Za-z][A-Za-z0-9]{0,60}(?:[-_][A-Za-z0-9]{1,60}){1,8}|(?:[A-Za-z_$][A-Za-z0-9_$]{0,60}\\.){1,6}[A-Za-z_$][A-Za-z0-9_$]{0,60}"],
  ["Name or identifier", "[a-z][a-z0-9]{0,60}(?:[A-Z][a-z0-9]{0,60}){1,8}|(?:[A-Z][a-z0-9]{1,60}){2,8}|[A-Za-z]{1,20}[0-9][A-Za-z0-9]{0,60}|[A-Z]{3,30}"],
];

function checkDetails(text, limit = 100) {
  if (typeof text !== "string" || !text) return { matches: [], more: false };
  const count = Number.isFinite(limit) ? Math.max(0, Math.min(DETAILS_MAX_MATCHES, Math.floor(limit))) : 100;
  const source = text.slice(0, DETAILS_MAX_TEXT);
  const scanner = new RegExp(`(^|[^\\p{L}\\p{N}_])(?:${DETAIL_RULES.map(([, pattern]) => `(${pattern})`).join("|")})(?=$|[^\\p{L}\\p{N}_])`, "gu");
  const matches = [];
  let found;
  while ((found = scanner.exec(source))) {
    if (matches.length === count) return { matches, more: true };
    const group = found.slice(2).findIndex((value) => value !== undefined);
    const start = found.index + found[1].length;
    // Sentence punctuation belongs to the surrounding words, even beside a path or URL.
    let end = start + found[group + 2].length;
    while (end > start && /[.,;:!?)]/.test(source[end - 1])) end -= 1;
    if (end > start) matches.push({ start, end, kind: DETAIL_RULES[group][0] });
  }
  return { matches, more: text.length > source.length };
}
