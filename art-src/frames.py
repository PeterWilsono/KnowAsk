# -*- coding: utf-8 -*-
"""给每条锦鲤预生成一段"摆尾"循环帧（WebP，带透明）。

按列做横向位移（行波），整条身子连续弯，不会像切片那样在接缝处折断：
    dy(x,t) = A(x) * sin(2π * 1.10 * x / W - 2π t)
    A(x)：鱼头（右）留一成幅度、越到尾（左）越大 —— 头微微摆、腰身起伏、尾鳍甩开，
    读起来才是"鱼在游"，而不是一张图在滑。

改完参数后要同步 app.js 里的 SPRITE.count。

运行：python art-src\frames.py（需要已装 Pillow，并把 art-src/koi-*.png 放好）
"""
import os
from PIL import Image
import numpy as np

SRC = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(SRC), "app", "static", "art")
N = 40                 # 一个循环 40 帧
OUT_W = 440            # 显示最大 224px，这里留 2 倍
PAD_Y = 40             # 上下留白，摆尾时不被裁掉
AMP = 0.09             # 尾巴最大位移 = 9% 画面宽


def build(src, stem, amp_ratio=AMP):
    im = Image.open(src).convert("RGBA")
    h = round(im.height * OUT_W / im.width)
    im = im.resize((OUT_W, h), Image.LANCZOS)
    arr = np.array(im).astype(np.float32)
    arr = np.pad(arr, ((PAD_Y, PAD_Y), (0, 0), (0, 0)))
    H, W = arr.shape[:2]

    cols = np.broadcast_to(np.arange(W)[None, :], (H, W))
    xs = np.arange(W) / (W - 1)
    amp = (amp_ratio * W) * (0.10 + 0.90 * ((1 - xs) ** 1.3))
    ys = np.arange(H)[:, None]

    for k in range(N):
        ph = 2 * np.pi * 1.10 * xs - 2 * np.pi * k / N
        dy = amp * np.sin(ph)
        yy = ys - dy[None, :]
        y0 = np.floor(yy).astype(np.int32)
        fy = (yy - y0)[..., None]
        ok0 = (y0 >= 0) & (y0 < H)
        ok1 = (y0 + 1 >= 0) & (y0 + 1 < H)
        y0c = np.clip(y0, 0, H - 1)
        y1c = np.clip(y0 + 1, 0, H - 1)
        out = (arr[y0c, cols] * (1 - fy) * ok0[..., None]
               + arr[y1c, cols] * fy * ok1[..., None])
        Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGBA").save(
            os.path.join(OUT, f"{stem}-f{k:02d}.webp"), "WEBP", quality=80, method=6)
    print(stem, "frames:", N, "size:", W, "x", H)


build(os.path.join(SRC, "koi-b.png"), "koi-b")
build(os.path.join(SRC, "koi-a.png"), "koi-a")
print("done")
