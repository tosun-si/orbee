"""Writes the Orbee logo files: the mark, the favicon and the wordmark lockups.

Run from this directory: python3 logo.py. It writes the mark (orbee*.svg), the lockups for
slides (orbee-wordmark*.svg, orbee-stacked*.svg) and the docs favicon
(../../website/public/favicon.svg); copy orbee.svg and orbee-dark.svg to website/src/assets/.

The transparent PNGs in png/ are for slide tools without SVG support, rendered with Chrome:
chrome --headless=new --default-background-color=00000000 --window-size=2400,646 \
  --screenshot=png/orbee-wordmark.png file://$PWD/orbee-wordmark.svg
(stacked: 1600,1264; mark: 1024,1024).
"""

from pathlib import Path

NAVY, HONEY, LIGHT = "#0B1F3A", "#F6B91A", "#E6ECF5"
HERE = Path(__file__).parent


def mark(ink: str, ids: str = "m") -> str:
    """The bee on its orbit, in a 200 x 200 frame (drawn content: x 4..196, y 22..160)."""
    return f'''<defs>
    <!-- the part of the orbit behind the bee is cut where the wings and the body are -->
    <mask id="{ids}-behind" maskUnits="userSpaceOnUse" x="0" y="0" width="200" height="200">
      <rect width="200" height="200" fill="#fff"/>
      <g transform="rotate(18 100 104)" fill="#000" stroke="#000" stroke-width="18">
        <ellipse cx="66" cy="88" rx="30" ry="15" transform="rotate(-22 66 88)"/>
        <ellipse cx="134" cy="88" rx="30" ry="15" transform="rotate(22 134 88)"/>
        <ellipse cx="100" cy="110" rx="23" ry="31"/>
        <circle cx="100" cy="63" r="15"/>
      </g>
    </mask>
    <clipPath id="{ids}-body"><ellipse cx="100" cy="110" rx="23" ry="31"/></clipPath>
  </defs>
  <g class="ink" fill="none" stroke="{ink}" stroke-width="7" stroke-linecap="round" stroke-linejoin="round">
    <!-- orbit, back half -->
    <g mask="url(#{ids}-behind)">
      <path transform="translate(100 116) rotate(-15)" d="M -92 0 A 92 30 0 0 1 92 0"/>
    </g>
    <g transform="rotate(18 100 104)">
      <!-- antennae -->
      <path d="M93 51 Q89 38 81 31 M107 51 Q111 38 119 31"/>
      <circle class="dot" cx="80" cy="30" r="4" fill="{ink}" stroke="none"/>
      <circle class="dot" cx="120" cy="30" r="4" fill="{ink}" stroke="none"/>
      <!-- wings -->
      <ellipse cx="66" cy="88" rx="30" ry="15" transform="rotate(-22 66 88)"/>
      <ellipse cx="134" cy="88" rx="30" ry="15" transform="rotate(22 134 88)"/>
      <!-- body, stripes, sting -->
      <ellipse cx="100" cy="110" rx="23" ry="31" fill="{HONEY}"/>
      <g class="dot" clip-path="url(#{ids}-body)" fill="{ink}" stroke="none">
        <rect x="70" y="99" width="60" height="7"/>
        <rect x="70" y="117" width="60" height="7"/>
      </g>
      <path class="dot" d="M97 143 L100 148 L103 143" fill="{ink}" stroke-width="5"/>
      <!-- head -->
      <circle class="dot" cx="100" cy="63" r="15" fill="{ink}" stroke="none"/>
    </g>
    <!-- orbit, front half, and the satellite on it -->
    <g transform="translate(100 116) rotate(-15)">
      <path d="M 92 0 A 92 30 0 0 1 -92 0"/>
      <circle cx="75.4" cy="17.2" r="8" fill="{HONEY}" stroke-width="6"/>
    </g>
  </g>'''


def favicon_mark(ink: str) -> str:
    """The mark for 16-48 px: no antennae, one stripe, thicker lines, in a 100 x 100 frame."""
    return f'''<defs>
    <clipPath id="f-body"><ellipse cx="50" cy="56" rx="17" ry="23"/></clipPath>
  </defs>
  <g class="ink" fill="none" stroke="{ink}" stroke-width="7" stroke-linecap="round" stroke-linejoin="round">
    <g transform="rotate(18 50 52)">
      <ellipse cx="27" cy="37" rx="18" ry="11" transform="rotate(-25 27 37)"/>
      <ellipse cx="73" cy="37" rx="18" ry="11" transform="rotate(25 73 37)"/>
      <ellipse cx="50" cy="56" rx="17" ry="23" fill="{HONEY}"/>
      <rect class="dot" clip-path="url(#f-body)" x="30" y="55" width="40" height="8" fill="{ink}" stroke="none"/>
      <circle class="dot" cx="50" cy="24" r="11" fill="{ink}" stroke="none"/>
    </g>
    <path transform="translate(50 62) rotate(-15)" d="M 46 0 A 46 15 0 0 1 -46 0"/>
  </g>'''


# "orbee" as monoline strokes, like the mark's lines: no font needed, renders the same everywhere.
# Baseline y=100, x-height 56 (bowls of radius 28 around y=72), ascender y=8. Drawn: x -7..361, y 1..107.
WORD = '''<g class="ink" fill="none" stroke="{ink}" stroke-width="13" stroke-linecap="round" stroke-linejoin="round">
    <circle cx="28" cy="72" r="28"/>
    <path d="M80 100 V60 Q80 44 110 44"/>
    <path d="M134 8 V100"/>
    <circle cx="162" cy="72" r="28"/>
    <path d="M212 72 H268 A28 28 0 1 0 261.4 90"/>
    <path d="M288 72 H344 A28 28 0 1 0 337.4 90"/>
  </g>'''


def word(ink: str) -> str:
    return WORD.replace("{ink}", ink)


def svg(view_box: str, body: str, style: str = "") -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}" role="img" aria-label="Orbee">\n'
        f"  <title>Orbee</title>{style}\n  {body}\n</svg>\n"
    )


ADAPTIVE = f"""
  <style>@media (prefers-color-scheme: dark) {{ .ink {{ stroke: {LIGHT} }} .dot {{ fill: {LIGHT} }} }}</style>"""


def write(name: str, content: str) -> None:
    (HERE / name).write_text(content)


for suffix, ink in (("", NAVY), ("-dark", LIGHT)):
    write(f"orbee{suffix}.svg", svg("2 -10 196 196", mark(ink)))
    # horizontal lockup: the mark at 1.3x the word's height, the word centred on the bee's body
    write(
        f"orbee-wordmark{suffix}.svg",
        svg(
            "-12 3 654 176",
            f'<g transform="translate(-4 -9) scale(1.1)">\n  {mark(ink)}\n  </g>\n'
            f'  <g transform="translate(250 44) scale(1.05)">\n  {word(ink)}\n  </g>',
        ),
    )
    # stacked lockup: the mark above the word, as on a title slide
    write(
        f"orbee-stacked{suffix}.svg",
        svg(
            "0 0 400 316",
            f'<g transform="translate(90 -14) scale(1.1)">\n  {mark(ink)}\n  </g>\n'
            f'  <g transform="translate(23 196) scale(1.0)">\n  {word(ink)}\n  </g>',
        ),
    )
write("../../website/public/favicon.svg", svg("0 0 100 100", favicon_mark(NAVY), ADAPTIVE))
