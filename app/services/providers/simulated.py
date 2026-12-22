"""
Simulated photo try-on (Rule 10: say when it is not real).

Never calls Clothsy. Used by the browser tests and by anyone working without a key.
Jobs become ready after a short delay, and the picture says on it that it is simulated.
The shopper's photo is never kept: the picture is drawn from the garment title alone.
"""
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

SIMULATED_DELAY_SECONDS = 2.0


def render_simulated_picture(title: str) -> bytes:
    width, height = 768, 1024
    image = Image.new("RGB", (width, height), (238, 234, 246))
    draw = ImageDraw.Draw(image)
    try:
        big = ImageFont.load_default(size=56)
        small = ImageFont.load_default(size=30)
    except TypeError:  # Very old Pillow
        big = small = ImageFont.load_default()

    # A simple figure outline so the page looks like a preview.
    draw.ellipse((314, 150, 454, 290), outline=(120, 110, 150), width=6)
    draw.rounded_rectangle((234, 310, 534, 760), radius=60, outline=(120, 110, 150), width=6)

    draw.rectangle((0, 0, width, 110), fill=(60, 40, 90))
    draw.text((width / 2, 55), "SIMULATED", font=big, fill="white", anchor="mm")
    draw.text((width / 2, 850), title[:60], font=small, fill=(60, 40, 90), anchor="mm")
    draw.text((width / 2, 900), "Not a real AI result", font=small, fill=(120, 110, 150), anchor="mm")

    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()
