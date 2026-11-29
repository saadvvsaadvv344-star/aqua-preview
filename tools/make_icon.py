"""Draws the Aqua Preview lozenge icon and writes aqua_preview.ico, aqua_preview_256.png and aqua_preview.icns (needs Pillow)."""
import os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = 2048


def lozenge(size):
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    k = S / 1024
    d.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(210 * k), fill=(14, 15, 18, 255))
    d.rounded_rectangle((int(14 * k), int(14 * k), S - int(15 * k), S - int(15 * k)), radius=int(198 * k), outline=(44, 49, 57, 255), width=int(6 * k))
    cx = cy = S // 2

    def rh(sx, sy):
        return (cx, cy - sy * k), (cx + sx * k, cy), (cx, cy + sy * k), (cx - sx * k, cy)
    T, R, B, L = rh(300, 380)
    C = (cx, cy)
    d.polygon([T, L, C], fill=(110, 245, 228, 255))
    d.polygon([T, R, C], fill=(61, 214, 198, 255))
    d.polygon([L, B, C], fill=(26, 170, 157, 255))
    d.polygon([R, B, C], fill=(14, 118, 110, 255))
    iT, iR, iB, iL = rh(135, 172)
    d.polygon([iT, iL, C], fill=(14, 118, 110, 255))
    d.polygon([iT, iR, C], fill=(26, 170, 157, 255))
    d.polygon([iL, iB, C], fill=(61, 214, 198, 255))
    d.polygon([iR, iB, C], fill=(110, 245, 228, 255))
    d.line([T, L], fill=(220, 255, 250, 255), width=int(9 * k))
    d.line([T, R], fill=(150, 250, 238, 255), width=int(5 * k))
    return im.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    big = lozenge(1024)
    lozenge(256).save(os.path.join(HERE, "aqua_preview_256.png"))
    lozenge(256).save(os.path.join(HERE, "aqua_preview.ico"), sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
    big.save(os.path.join(HERE, "aqua_preview.icns"))
    big.save(os.path.join(HERE, "aqua_preview_1024.png"))
    print("icons written")
