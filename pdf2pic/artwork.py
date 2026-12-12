"""Small, resolution-independent illustrations for the native Tk widgets."""

from PIL import Image, ImageDraw, ImageFilter, ImageFont


def rounded(size, radius, fill, outline=None):
    # Draw at 3x to keep the nine-slice corners smooth on standard DPI screens.
    image = Image.new("RGBA", (size * 3, size * 3))
    ImageDraw.Draw(image).rounded_rectangle(
        (0, 0, size * 3 - 1, size * 3 - 1), radius * 3, fill, outline, width=3,
    )
    return image.resize((size, size), Image.Resampling.LANCZOS)


def logo(size):
    image = Image.new("RGBA", (128, 128))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, 127, 127), 32, "#315EF3")
    draw.rounded_rectangle((24, 21, 86, 89), 9, "#A7CEFF")
    draw.rounded_rectangle((39, 36, 104, 105), 9, "white")
    draw.ellipse((52, 49, 65, 62), "#FFAE47")
    draw.polygon([(47, 89), (62, 72), (71, 81), (85, 63), (96, 77), (96, 95), (47, 95)], "#315EF3")
    return image.resize((size, size), Image.Resampling.LANCZOS)


def illustration(media, width):
    """Draw a document stack with a photo or video in the foreground."""
    unit = 4
    image = Image.new("RGBA", (220 * unit, 144 * unit))
    draw = ImageDraw.Draw(image)
    for x, y, r, color in [
        (35, 56, 3, "#98B5FF"), (169, 32, 3, "#FFB86B"),
        (30, 106, 2, "#FFBB6F"), (190, 88, 2, "#93B3FF"),
    ]:
        draw.ellipse(((x-r)*unit, (y-r)*unit, (x+r)*unit, (y+r)*unit), color)
    for x, y, r in [(38, 31, 6), (182, 53, 5), (166, 119, 4)]:
        draw.regular_polygon((x*unit, y*unit, r*unit), 4, 45, "#BCCFFF")

    def layer(card, x, y, angle):
        rotated = card.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
        shadow = Image.new("RGBA", image.size)
        shadow.paste("#23479930", (x*unit, (y+5)*unit, x*unit+rotated.width,
                                   (y+5)*unit+rotated.height), rotated)
        image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(5*unit)))
        image.alpha_composite(rotated, (x*unit, y*unit))

    doc = Image.new("RGBA", (292, 376))
    pen = ImageDraw.Draw(doc)
    pen.rounded_rectangle((0, 0, 291, 375), 32, "white", "#CAD9FA", width=5)
    pen.polygon([(203, 0), (292, 0), (292, 89)], (0, 0, 0, 0))
    pen.polygon([(203, 0), (203, 88), (291, 88)], "#D8E5FF")
    for y, length in ((202, 211), (242, 182), (282, 158)):
        pen.rounded_rectangle((40, y, length, y+11), 5, "#CBDBFA")
    pen.rounded_rectangle((32, 66, 179, 155), 16, "#F46B43" if media else "#F15C58")
    try:
        face = ImageFont.truetype("segoeuib.ttf", 54)
    except OSError:
        face = ImageFont.load_default()
    pen.text((105, 106), "PPT" if media else "PDF", font=face, fill="white", anchor="mm")
    layer(doc, 43, 13, 12)

    photo = Image.new("RGBA", (352, 280))
    pen = ImageDraw.Draw(photo)
    pen.rounded_rectangle((0, 0, 351, 279), 34, "white", "#CCDAFB", width=4)
    pen.rounded_rectangle((21, 21, 330, 258), 18, "#C1E1FF")
    pen.ellipse((228, 53, 281, 106), "#FFB444")
    pen.polygon([(22, 178), (98, 93), (245, 245), (22, 245)], "#779EFA")
    pen.polygon([(106, 232), (197, 127), (260, 186), (295, 148),
                 (330, 186), (330, 232)], "#426DED")
    pen.rounded_rectangle((21, 210, 330, 258), 15, "#426DED")
    pen.rectangle((21, 210, 330, 233), "#426DED")
    if media:
        pen.ellipse((108, 70, 244, 206), "#2E55D7")
        pen.polygon([(156, 104), (156, 173), (212, 138)], "white")
    layer(photo, 83, 49, -8)
    return image.resize((width, round(width * 144 / 220)), Image.Resampling.LANCZOS)
