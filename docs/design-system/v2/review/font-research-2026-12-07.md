# Typeface research for Talkies (7 December 2026)

Brief: one face (or a pair) for the interface and transcripts at 12–17 px and a few big lines at 28–40 px, on macOS and GNOME, in light and dark over glass. It must have tabular figures and a licence that allows shipping inside both apps.

Excluded:

- what the owner rejected: Apple system fonts, a serif for transcripts, Instrument Sans and Instrument Serif
- the faces generated designs default to: Inter, Geist, DM Sans, Manrope, Plus Jakarta Sans, Poppins, Space Grotesk, Playfair, Outfit, Sora

Free faces were checked by downloading the font files into a scratch folder and reading their tables with fontTools (figures, axes, x-height). Licences were read from each family's OFL.txt in github.com/google/fonts and from the licence file inside the Fontshare download. Commercial terms come from the foundries' licence pages.

## Main face (interface and transcripts)

| Face | Licence | Tabular figures, axes | Why |
|------|---------|-----------------------|-----|
| ABC Diatype (Dinamo) | Commercial. One App licence per app, all platforms; price on request, set by company size. Files must not be extractable. abcdinamo.com/licenses | Yes; variable | Warm yet sharp, made for reading on screen. The premium choice. |
| Mona Sans (GitHub with Degarism) | SIL OFL; "Mona" is a reserved name, so a modified copy must be renamed | Yes; width 75–125, weight 200–900; x-height 0.517 | Humane grotesk; the width axis gives a display cut from the same file. |
| Söhne (Klim) | Commercial App licence priced by active users; desktop use needs Klim's written confirmation. klim.co.nz/licences/app-fonts/ | Yes; weight 200–900 (full family only) | Excellent, but ChatGPT's face until its 2025 rebrand: reads as borrowed on an AI product. |
| Atkinson Hyperlegible Next (Braille Institute) | SIL OFL | Yes; weight 200–800; x-height 0.496 | I, l and 1 are always distinct; the easiest to check a transcript in. |
| Commissioner (Kostas Bartsokas) | SIL OFL | Yes; weight, slant, flare, volume | Flare gives transcripts a humanist warmth while the interface stays plain. |
| Schibsted Grotesk (Bakken & Bæck) | SIL OFL | Yes; weight 400–900; x-height 0.527 | Built for a news publisher; clear at 13–14 px. |
| Switzer (Indian Type Foundry, Fontshare) | ITF Free Font License 2.0: app embedding allowed; public repositories, redistribution and format conversion forbidden | All figures fixed-width; weight 100–900 | Crisp neo-grotesk, but the licence rules out the public repo and Linux packages. |
| Onest | SIL OFL | Yes; weight 100–900; x-height 0.527 | Friendly, open, rarely used yet. |
| Host Grotesk (Element Type) | SIL OFL | All figures fixed-width; weight 300–800 | Neat contemporary grotesk. |

Inspected and left out: Ranade, General Sans, Supreme and Synonym (no tabular figures); Albert Sans and Rethink Sans (weaker fit).

## Display (optional, a few big lines, no italic mixing)

- Mona Sans at width 112–125, from the same file as the main face.
- Funnel Display (NORD ID; SIL OFL).
- GT Standard L (Grilli Type; commercial App add-on priced by active users).
- Bricolage Grotesque (SIL OFL; full of character, but becoming a common pick).

## Pairings

1. **Mona Sans everywhere.** Free, OFL, safe for Linux packaging, with tabular figures and both axes in one file.
2. **ABC Diatype with Diatype Extended.** The premium option: warm enough that transcripts read as speech, and not tied to an AI brand. Needs a quote from Dinamo.
3. **Atkinson Hyperlegible Next with Funnel Display.** The most legible option for checking dictated text, with character in the big lines. Both OFL.

Caveats: the commercial App prices are not published. Switzer's licence conflicts with a public repository.
