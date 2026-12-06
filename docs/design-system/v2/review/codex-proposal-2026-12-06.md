# Talkies design system v2

Keep the Mac toolbar and menu-bar dropdown as they are. The biggest improvement is inside the window: give spoken words a more conversational face, reserve elevation for the thing being read, and let Home and Settings use fewer containers. Borrow the Linux mock’s grouped rows and restrained use of color. Let each platform draw its own chrome.

## 1. Palette

Use Cloud Dancer as the light canvas and as primary text on dark sea-charcoal. Aqua Splash fills the primary action. Its deepened relative carries links, focus, and chart marks on light backgrounds. The **live microphone** keeps its distinctive aqua level bars and explicit “Listening” label. A Mocha-derived terracotta, lifted toward Peach Fuzz in dark mode, identifies recording duration and meeting speaker headings.

| Token | Light | Dark |
|---|---|---|
| `canvas` | `#F0EEE9` | `#172023` |
| `sidebar-tint` · opaque reference | `#E5EBE7` | `#202E31` |
| `surface-1` · grouped rows | `#F7F6F4` | `#232E31` |
| `surface-2` · reading pane | `#FBFBFA` | `#2B383B` |
| `surface-3` · floating controls | `#FEFEFE` | `#354346` |
| `hairline` · on surface-1 | `#D8DAD9` | `#3D474A` |
| `ink-1` · text | `#202B2B` | `#F0EEE9` |
| `ink-2` · supporting text | `#3F5151` | `#CCD4D2` |
| `ink-3` · captions | `#495958` | `#BAC5C3` |
| `accent` · fill | `#85CED1` | `#85CED1` |
| `accent-ink` · text, focus | `#115B60` | `#9DDDDD` |
| `accent-on` · text on fill | `#122E30` | `#122E30` |
| `accent-soft` · selection on surface-1 | `#DBE3E2` | `#33484B` |
| `warm` · recording, meetings | `#794932` | `#FFBE98` |
| `success` | `#315D40` | `#9CD8AB` |
| `warn` | `#725011` | `#F1CA83` |
| `danger` | `#923C35` | `#FFAA9E` |

**Calculated text contrast**, light/dark respectively: primary text on canvas **12.56:1 / 14.29:1**; accent text on canvas **6.73:1 / 10.91:1**; caption on selected row **5.64:1 / 5.47:1**; button label on Aqua **8.05:1** in both. Across canvas, all three resolved surfaces, and selection, the lowest ratio for warm or semantic text is **5.51:1 light / 5.30:1 dark**. These checks cover the proposed composites. Native glass over wallpaper still needs visual verification. [WCAG AA text contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)

## 2. Material and opacity

Values below are sRGB source color at opacity. Resolve page surfaces directly over canvas. Apply row states over surface-1, one state at a time.

| Layer | Light | Dark |
|---|---|---|
| Sidebar tint reference | `#85CED1` at 10% | `#85CED1` at 8% |
| Mac toolbar and sidebar | Native material, 0% added overlay | Same |
| Surface-1 / 2 / 3 | White at 48 / 76 / 96% | `#47595B` at 25 / 42 / 62% |
| Web popover | `#FEFEFE` at 96% | `#354346` at 96% |
| Selection | `#115B60` at 12% | `#85CED1` at 16% |
| Hover / pressed | `#162E30` at 4 / 8% | White at 5 / 9% |
| Hairline | `#162E30` at 14% | White at 12% |

Give the reading pane and popovers a **0.5px inset top edge**, white at 70% light / 14% dark. Only floating popovers get `backdrop-filter: blur(12px)` and a `0 6px 20px` black shadow at 12% / 28%. Cards have zero blur and zero drop shadow. With reduced transparency, use the opaque hex values. On GTK, use the resolved sidebar color, native header bar, boxed lists, and native accent/focus treatment. The Mac sidebar tint is a mock reference; `NavigationSplitView` owns the actual material. [Mac shell](../../../../src/talkies/native/window.swift:236)

## 3. Typography

**Mac** — UI `-apple-system, system-ui, sans-serif`; speech `"Avenir Next", -apple-system, sans-serif`.  
**Linux** — UI `"Adwaita Sans", Cantarell, system-ui, sans-serif`; speech `Cantarell, "Noto Sans", system-ui, sans-serif`. Use installed faces only.

| Role | Face | Size / line-height, px | Weight | Tracking |
|---|---|---:|---:|---:|
| Page title | UI | 28 / 34 | 650 | −0.025em |
| Section header | UI | 17 / 23 | 600 | −0.012em |
| Card title | UI | 15 / 20 | 600 | 0 |
| Body | UI | 14 / 21 | 400 | 0 |
| Transcript list | Speech | 16 / 23 | 400 | 0 |
| Transcript detail | Speech | 19 / 29 | 400 | 0 |
| Meta / caption | UI | 13 / 18 | 400 | 0 |
| KPI / timer | UI, tabular digits | 26 / 32 · 13 / 18 | 600 · 500 | −0.02em · 0 |

The current serif makes a two-word utterance like “Okay, so” look like a published quotation. Avenir Next’s round forms and Cantarell’s humanist shapes suit conversational fragments. Regular weight, sentence case, and extra leading distinguish speech from controls even when the fallback faces coincide. Use the speech stack in transcript editing and speaker-separated meetings too.

## 4. Geometry and motion

Let the OS own the window corners. For nested rounded surfaces, subtract the inset from the outer radius: a 20px popover with an 8px inset takes a 12px inner group. Use 16px cards, 12px list groups, 8px Mac buttons, and pill-shaped filter chips. Space on **4, 8, 12, 16, 24, 32px** increments. Use 24px page gutters, 32px buttons and chips, 36px navigation rows, 48px settings rows, and 64px minimum transcript rows that grow with text.

Give keyboard focus a 2px solid `accent-ink` ring with 2px offset. Add a 2px leading mark to selected history rows. Use 90ms for press feedback, 140ms for selection, and 180ms for pane transitions with `cubic-bezier(.2,.8,.2,1)`. Reduced Motion switches states immediately.

## 5. Page changes

- **Home.** Keep “242 words, 4 min saved” as the headline. Put the four KPIs in one strip. The screenshot’s thirteen zero-day stubs look like activity; draw one baseline, leave zero days empty, and label the two weeks beneath it. Make Recent one grouped list and replace repeated blue “T” tiles with a small Terminal glyph.
- **History.** Align the reading pane with the first row by removing `.det`’s fixed 42px top margin. Keep search and all five filters inline when they fit. At narrow widths use search plus a **Filter** menu, then list-to-detail navigation with Back. Show elapsed/total beside the waveform, let the model name wrap, and keep Copy and Fix a word visible. Move Compare models and Discard into an overflow menu. [Current History layout](../../../../src/talkies/web/app.css)
- **Settings.** Start with Transcription beneath the native Settings title. Put model and engine status in one group, then give switches a common trailing edge. Resolve the screenshot’s clearest contradiction: an enabled paste switch should read “Pastes into the active app.” When disabled, show “Copies to the clipboard.”

## 6. Retire from the spec

Remove the Google Fonts import and preconnect, the Newsreader/New York `--read` stack, the hard-coded Mac window radius, the fixed-light `.gn` palette, and the blanket outline shared by cards, fields, and chips. Replace “aqua means live” with a precise rule: **animated aqua level bars plus “Listening” mean live capture**. Give Ready a quiet success indicator. The current Swift footer assigns Ready and Recording the same accent. [Design foundations](../../../../docs/design-system/index.html:16) · [Native status footer](../../../../src/talkies/native/window.swift:158)
