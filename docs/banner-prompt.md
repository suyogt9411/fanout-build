# `docs/banner.png` — provenance

The header art is the one image in `docs/` that no script draws. The four board frames, `unfold.*`,
`timeline.*` and `fanout.gif` are generated from a real run
([../README.md](../README.md) · [walkthrough.md](walkthrough.md)); this one is illustration, and it is
labelled as such in the README's alt text.

## How it was made

Generated with Qoder's `ImageGen` tool at `1792x1024`, then resized to 1200 px wide with Pillow
(`Image.LANCZOS`) and saved as an unquantised PNG — 593 KB. A 256-colour quantise halves the bytes but
bands the dark glow field, so the header ships full-colour at a width the README column actually
renders at.

## Palette

The hues are the board's own, read out of `scripts/monitor.html`, so the art and the screenshots look
like one product: background `#05070c` / `#0a0f18`, cyan `#3fe0d5` (the orchestrator), lime `#b7f24a`
(a closed green task), amber `#ffb020` (a card mid-fill), red `#ff5470` (a refused gate), violet
`#9d7bff` (the folded digest).

## Prompt

```text
Use case: GitHub repository header banner for an open-source developer tool, 16:9 wide
Primary request: an editorial technical illustration of one orchestrating session fanning out into
parallel worker cards and folding back into a single digest
Scene/backdrop: very dark navy void (#05070c to #0a0f18) with a faint blueprint grid and a soft
horizontal glow band, generous empty negative space on the left third for a title to be overlaid later
Subject: at left, one large rounded rectangle card glowing cyan (#3fe0d5) with a thin lime outline;
from it, six thin luminous threads fan out to the right into a loose 3x2 constellation of smaller
rounded cards floating at slightly different depths — four cards lit lime-green (#b7f24a), one amber
(#ffb020) mid-progress with a partial fill, one red (#ff5470) with a small cross mark; the threads
converge again at far right into one neat stacked sheet of folded paper emitting a soft violet
(#9d7bff) glow
Style/medium: flat vector-inspired tech illustration with subtle bloom, grain-free, high contrast on
dark, restrained palette of cyan, lime, amber, red, violet on near-black navy; looks like a polished
developer-tools brand art, not a stock 3D render
Composition/framing: horizontal reading flow left to right, asymmetric, cards varying in size for
depth, at least 25% empty background, no cropping of any card
Lighting/mood: cool ambient darkness, self-illuminated cards, calm and precise
Text (verbatim): none
Constraints: absolutely no text, no letters, no numbers, no words, no logos, no watermark, no UI
chrome, no human figures, no code snippets; do not add extra cards beyond the described six plus one;
palette must stay within the listed hues
```

## Reproducing it

1. Re-run the prompt above through any image generator that takes a 16:9 request.
2. Resize to 1200 px wide, unquantised:

```bash
python -I - <<'PY'
from PIL import Image
im = Image.open("source.png").convert("RGB")
im.resize((1200, round(im.height * 1200 / im.width)), Image.LANCZOS).save("docs/banner.png", optimize=True)
PY
```

3. `python tools/check_repo.py` then checks the file exists, sits between 20 KB and 900 KB, is
embedded in the README with alt text, and that this provenance file still names the tool and the
board's hexes.

## Rejected variant

A second direction was generated — isometric cube, three glowing ribbons braiding into a folded sheet,
far more negative space. It reads better as a social card and worse as an explanation: the ribbons do
not show a worker, a gate or a refusal. Kept here as the description of what was tried, not in `docs/`.

## Social preview card — `docs/social-preview.png`

The same art at the size GitHub renders when the repo URL is pasted into a chat or a feed: **1200x630**,
under the 1 MB cap. It is a centre crop of `docs/banner.png` (686 -> 630 px, 28 px lost top and bottom),
so nothing is re-generated and the two images cannot drift apart:

```bash
python -I -c "from PIL import Image; im=Image.open('docs/banner.png'); t=(im.height-630)//2; \
im.crop((0,t,im.width,t+630)).save('docs/social-preview.png', optimize=True)"
```

The crop costs nothing visually: the orchestrator, all six worker cards, the threads and the folded
digest sit in the middle band, and what is trimmed is empty glow.

**There is no API for this.** `GET`, `POST`, `PUT` and `PATCH` on `/repos/{owner}/{repo}/social_preview`
all return `404 Not Found` against this repo with `admin: true` on the token (checked 2026-12-30), and the
string does not appear anywhere in `docs.github.com/en/rest/repos/repos.md`. GitHub exposes social
preview only in the web UI: **Settings -> General -> Social preview -> Upload image**, then **Save**.
`tools/check_repo.py` gates the file's existence, its exact `1200x630` header, the 1 MB cap, and that the
banner is never smaller than the crop derived from it.
