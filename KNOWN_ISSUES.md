# Devanagari rendering

The earlier report that Devanagari text "does not render" is stale. The
font, CSS token, and holiday rendering were restored after that diagnosis;
what remains is a browser visual check.

## Current state

- `frontend/index.html` loads `Noto Sans Devanagari` (400/500) alongside
  Geist, Inter Tight, and JetBrains Mono.
- `frontend/src/index.css` defines `--font-np` with the Devanagari family
  stack ahead of the generic sans-serif fallback.
- `frontend/src/views/CalendarView.tsx` renders each holiday's `name_np`
  with `fontFamily: var(--font-np)` and `lang="ne"`.
- Bikram Sambat calendar dates remain Latin transliteration by design
  (`Kartik 1`), matching how a Nepali patro prints them and avoiding a
  dependency on a webfont for every date label. See `frontend/src/utils/nepaliDate.ts`.

## Remaining verification

Open the calendar in a browser with network access and confirm:

1. A `Noto+Sans+Devanagari` woff2 request is made and returns 200.
2. Holiday names paint in Devanagari.
3. Inspecting a holiday `name_np` element shows computed `font-family`
   resolving to the Devanagari stack from `--font-np`.

This visual check was not performed here because no browser was available
in the investigation environment; the code and asset state above are
verified from the bundle and source.
