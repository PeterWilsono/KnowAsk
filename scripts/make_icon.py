"""生成应用图标（多尺寸 ICO）。

几何化的 K：黑底圆角 + 琥珀色三笔，小到 16px 也能认出是"知问"。
素材不依赖外部字体，任何机器上重跑结果一致。
"""
from pathlib import Path

from PIL import Image, ImageDraw

BG = (14, 16, 19, 255)
AMBER = (232, 163, 61, 255)
EDGE = (232, 163, 61, 60)

SCALE = 4  # 4 倍超采样再缩小，边缘才干净
SIZE = 256 * SCALE


def draw_icon() -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = 8 * SCALE
    radius = 56 * SCALE
    d.rounded_rectangle(
        (pad, pad, SIZE - pad, SIZE - pad), radius=radius, fill=BG,
        outline=EDGE, width=2 * SCALE,
    )

    w = 26 * SCALE
    # 竖笔
    d.line([(92 * SCALE, 80 * SCALE), (92 * SCALE, 176 * SCALE)],
           fill=AMBER, width=w, joint="curve")
    # 上斜笔
    d.line([(92 * SCALE, 128 * SCALE), (160 * SCALE, 80 * SCALE)],
           fill=AMBER, width=w)
    # 下斜笔
    d.line([(92 * SCALE, 128 * SCALE), (160 * SCALE, 176 * SCALE)],
           fill=AMBER, width=w)
    # 三笔的圆头
    for cx, cy in ((92, 80), (160, 80), (160, 176), (92, 176)):
        r = w // 2
        d.ellipse((cx * SCALE - r, cy * SCALE - r, cx * SCALE + r, cy * SCALE + r),
                  fill=AMBER)
    return img.resize((256, 256), Image.LANCZOS)


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    out = root / "installer"
    out.mkdir(exist_ok=True)
    icon = draw_icon()
    ico = out / "knowask.ico"
    icon.save(ico, format="ICO",
              sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    png = out / "knowask.png"
    icon.save(png, format="PNG")
    print(ico, ico.stat().st_size, "bytes")
    print(png)


if __name__ == "__main__":
    main()
