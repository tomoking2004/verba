"""Make the splash screen of the exe: the icon and the name of the app, as on the README's banner, over a word that says it is starting.

The exe shows it from the moment it is opened, while it unpacks itself, until the window has loaded the page.
It is in the default theme, as the icon of the exe is: the image is fixed when the exe is built.
The exe shows an image pixel for pixel, so there is one for each display scale of Windows (SCALES):
splash-100.png, splash-125.png and so on, each drawn at its own size and not stretched from another.
Its corners are round. The exe shows a pixel or leaves it out, with nothing in between, so the images are cut
to whole pixels along the corners (a pixel is kept if the shape covers half of it or more).
Called by build.ps1, with the folder to write them in. verba.spec puts them in the exe.
"""

import io
import sys
from pathlib import Path

import resvg_py
from PIL import Image

sys.dont_write_bytecode = True  # Importing verba must not leave __pycache__ in the repository.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from verba.config import APP_NAME, THEME_IDS  # noqa: E402
from verba.themes import icon_svg, palette  # noqa: E402

THEME = THEME_IDS[0]
COLOURS = palette(THEME)
CAPTION = "起動しています"
SCALES = (100, 125, 150, 175, 200, 225, 250, 300, 350)  # Display scales (%). Each gives a whole number of pixels.
# Lengths in logical pixels, which a display scale multiplies.
WIDTH, HEIGHT = 480, 296  # A golden rectangle, as the window is
RADIUS = 12  # Of the corners, as the banner has
ICON = 88
NAME_SIZE = 54  # The type of the name, in the proportion to the icon that the banner has
GAP = 24  # From the icon to the name
LIFT = 8  # How far above the middle the icon and the name sit, with the caption under them
CAPTION_SIZE = 13
CAPTION_BOTTOM = 36  # From the baseline of the caption down to the edge
GROUND_END = .7  # Where the ground reaches its darker colour, along the diagonal
BORDER_OPACITY = .22

NAME = """<text x="{x}" y="{y}" font-family='{serif}' font-weight="{weight}" font-size="{size}" letter-spacing="{tracking}" fill="{fill}">{name}</text>"""
SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="{pixels_wide}" height="{pixels_high}" viewBox="0 0 {width} {height}">
  <defs>
    <linearGradient id="ground" gradientUnits="userSpaceOnUse" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">
      <stop offset="0" stop-color="{ground_a}"/><stop offset="{ground_end}" stop-color="{ground_b}"/>
    </linearGradient>
  </defs>
  <rect width="{width}" height="{height}" fill="url(#ground)"/>
  <rect x="{inset}" y="{inset}" width="{inner_width}" height="{inner_height}" rx="{inner_radius}" fill="none" stroke="{line}" stroke-opacity="{line_opacity}" stroke-width="{border}"/>
  {icon}
  {name}
  <text x="{middle}" y="{caption_y}" text-anchor="middle" font-family='{sans}' font-size="{caption_size}" fill="{caption_fill}">{caption}</text>
</svg>"""
SHAPE = """<svg xmlns="http://www.w3.org/2000/svg" width="{pixels_wide}" height="{pixels_high}" viewBox="0 0 {width} {height}">
  <rect width="{width}" height="{height}" rx="{radius}"/>
</svg>"""


def drawn(svg: str) -> Image.Image:
    """Return an SVG as an image."""
    return Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=svg)))).convert("RGBA")


def name_svg(x: float, y: float, fill: str) -> str:
    """Return the name of the app as the brand sets it (the serif, in bold, tracked), starting at x on the baseline y."""
    return NAME.format(x=x, y=y, serif=COLOURS["serif"], weight=COLOURS["w-bold"], size=NAME_SIZE,
                       tracking=NAME_SIZE * float(COLOURS["track-head"].removesuffix("em")), fill=fill, name=APP_NAME)


def name_ink() -> tuple[float, float, float]:
    """Return where the ink of the name lies: its left and right from the start, and its top from the baseline.

    Measured from a drawing of it, so that the icon and the name can be centred as they are seen.
    """
    zoom, x, y = 8, NAME_SIZE, NAME_SIZE * 2  # Drawn large, with room around the start of the baseline
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{NAME_SIZE * 5 * zoom}" height="{NAME_SIZE * 3 * zoom}" '
           f'viewBox="0 0 {NAME_SIZE * 5} {NAME_SIZE * 3}">{name_svg(x, y, "#fff")}</svg>')
    left, top, right, _ = drawn(svg).getchannel("A").getbbox()
    return left / zoom - x, right / zoom - x, top / zoom - y


def splash_svg(scale: int) -> str:
    """Return the splash screen for a display scale (%) as an SVG, in the colours and the typefaces of the default theme.

    The ground fills the rectangle (splash_image() cuts the corners). The border and the edges of the icon
    fall on whole pixels at every scale, so that they stay sharp.
    """
    factor = scale / 100

    def whole(length: float) -> float:
        """Return the length nearest to this one that is a whole number of pixels at the scale."""
        return int(length * factor + .5) / factor

    border = whole(1)
    left, right, top = name_ink()
    icon_x = whole((WIDTH - ICON - GAP - (right - left)) / 2)
    icon_y = whole((HEIGHT - ICON) / 2 - LIFT)
    place = f'<svg x="{icon_x}" y="{icon_y}" width="{ICON}" height="{ICON}" '
    # The capitals of the name are centred on the icon, then raised a little: the small letters hang low.
    baseline = icon_y + ICON / 2 - top / 2 - NAME_SIZE * .04
    # The ground runs along the diagonal, as a gradient at 135deg does in CSS.
    reach = (WIDTH + HEIGHT) / 4
    return SVG.format(pixels_wide=round(WIDTH * factor), pixels_high=round(HEIGHT * factor), width=WIDTH, height=HEIGHT,
                      x1=WIDTH / 2 - reach, y1=HEIGHT / 2 - reach, x2=WIDTH / 2 + reach, y2=HEIGHT / 2 + reach,
                      ground_a=COLOURS["surface"], ground_b=COLOURS["side"], ground_end=GROUND_END,
                      inset=border / 2, inner_width=WIDTH - border, inner_height=HEIGHT - border, border=border,
                      inner_radius=RADIUS - border / 2,
                      line=COLOURS["gold-hi"], line_opacity=BORDER_OPACITY,
                      icon=icon_svg(THEME).replace("<svg ", place, 1),
                      name=name_svg(icon_x + ICON + GAP - left, baseline, COLOURS["gold"]),
                      middle=WIDTH / 2, caption_y=HEIGHT - CAPTION_BOTTOM, sans=COLOURS["sans"],
                      caption_size=CAPTION_SIZE, caption_fill=COLOURS["ink-3"], caption=CAPTION)


def splash_image(scale: int) -> Image.Image:
    """Return the splash screen for a display scale (%), its corners cut round: each pixel is either there or not."""
    image = drawn(splash_svg(scale))
    shape = drawn(SHAPE.format(pixels_wide=image.width, pixels_high=image.height, width=WIDTH, height=HEIGHT,
                               radius=RADIUS)).getchannel("A")
    image.putalpha(shape.point(lambda cover: 255 if cover >= 128 else 0))
    return image


def main() -> None:
    """Write the splash screen of every scale into the folder given."""
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    for stale in folder.glob("splash-*.png"):  # Of a scale no longer made: verba.spec takes every image in the folder.
        stale.unlink()
    for scale in SCALES:
        splash_image(scale).save(folder / f"splash-{scale}.png")


if __name__ == "__main__":
    main()
