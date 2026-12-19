"""Render an NFT visibility report with the collection gallery artwork."""
from io import BytesIO

from PIL import ImageDraw

from tools.nft_gallery import ORANGE, WIDTH, background, brand_mark, label


def draw_visibility(name, audience, panels):
    image = background(622).copy()
    draw = ImageDraw.Draw(image)
    brand_mark(image, 42, 28, 65)
    label(draw, 123, 60, "NFT profile preview", 50, 870)
    label(draw, 44, 139, name, 54, 610)
    label(draw, WIDTH - 42, 143, audience, 33, 390, ORANGE, anchor="rm")
    for i, (title, public, details) in enumerate(panels):
        top = 192 + i * 132
        draw.rounded_rectangle((40, top, WIDTH - 40, top + 111), 18, fill="#1b1c1e", outline="#414245", width=2)
        label(draw, 63, top + 32, title, 44, 712)
        label(draw, WIDTH - 64, top + 32, "Visible" if public else "Private",
              38, 260, ORANGE if public else "#cbcbcf", anchor="rm")
        label(draw, 65, top + 80, details, 33, 949, "#d4d4d7")
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=92, optimize=True)
    return buffer.getvalue()
