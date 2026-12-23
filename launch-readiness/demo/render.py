"""Turn an asciinema v2 .cast file into a GIF: render.py IN.cast OUT.gif [--footer TEXT] [--max-wait S].

Any wait longer than --max-wait is shortened to it. The text is what the recording holds; only the footer
bar is added.
"""

import argparse
import json
from pathlib import Path

import pyte
from PIL import Image, ImageDraw, ImageFont

BG, FG = (17, 20, 27), (221, 225, 232)
COLORS = {"default": FG, "green": (126, 211, 133), "brown": (240, 196, 92), "cyan": (98, 196, 220),
          "red": (240, 110, 110)}
DIM = (138, 146, 160)
STEP = 0.12  # seconds; screens that change faster than this share one frame


class Screen(pyte.Screen):
    """pyte drops the dim attribute, so carry it as a colour."""

    def select_graphic_rendition(self, *attrs, **kwargs):
        super().select_graphic_rendition(*attrs, **kwargs)
        if 2 in attrs:
            self.cursor.attrs = self.cursor.attrs._replace(fg="dim")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cast", type=Path)
    parser.add_argument("gif", type=Path)
    parser.add_argument("--footer", default="")
    parser.add_argument("--max-wait", type=float, default=1.6)
    parser.add_argument("--font", default="/System/Library/Fonts/Menlo.ttc")
    parser.add_argument("--size", type=int, default=17)
    args = parser.parse_args()
    lines = args.cast.read_text().splitlines()
    head = json.loads(lines[0])
    screen = Screen(head["width"], head["height"])
    stream = pyte.Stream(screen)
    font = ImageFont.truetype(args.font, args.size, index=0)
    bold = ImageFont.truetype(args.font, args.size, index=1)
    small = ImageFont.truetype(args.font, args.size - 3, index=0)
    cell, row, pad = font.getlength("M"), args.size + 5, 14
    size = (int(cell * head["width"]) + 2 * pad, row * head["height"] + 2 * pad + 26)

    # A fixed palette (each colour blended with the background) keeps small coloured text from turning grey.
    shades = [tuple(round(b + (c - b) * i / 15) for b, c in zip(BG, color))
              for color in (FG, DIM, *list(COLORS.values())[1:]) for i in range(16)]
    palette = Image.new("P", (1, 1))
    palette.putpalette([v for shade in shades for v in shade])

    def draw():
        image = Image.new("RGB", size, BG)
        pen = ImageDraw.Draw(image)
        for y in range(head["height"]):
            for x in range(head["width"]):
                char = screen.buffer[y][x]
                if char.data.strip():
                    color = DIM if char.fg == "dim" else COLORS.get(char.fg, FG)
                    pen.text((pad + x * cell, pad + y * row), char.data, font=bold if char.bold else font, fill=color)
        pen.line((0, size[1] - 32, size[0], size[1] - 32), fill=(45, 51, 63))
        pen.text((pad, size[1] - 25), args.footer, font=small, fill=DIM)
        return image.quantize(palette=palette, dither=Image.Dither.NONE)

    frames, waits, cut = [], [], 0.0
    last = json.loads(lines[1])[0]  # setup before the first output would be a blank screen
    pending = 0.0
    for raw in lines[1:]:
        when, kind, data = json.loads(raw)
        gap, last = when - last, when
        cut += max(0.0, gap - args.max_wait)
        pending += min(gap, args.max_wait)
        if kind != "o":
            continue
        if pending >= STEP:
            frames.append(draw())
            waits.append(pending)
            pending = 0.0
        stream.feed(data)
    frames.append(draw())
    waits.append(pending + 3.0)
    frames[0].save(args.gif, save_all=True, append_images=frames[1:], loop=0, optimize=False,
                   duration=[max(20, round(w * 100) * 10) for w in waits])
    print(json.dumps({"seconds": round(sum(waits), 1), "recorded_seconds": round(last, 1), "waits_cut": round(cut, 1),
                      "frames": len(frames), "pixels": size, "bytes": args.gif.stat().st_size}))


if __name__ == "__main__":
    main()
