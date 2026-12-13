"""视觉坐标辅助渲染：全屏 Axis-Grid 刻度标尺、无损局部放大 ZoomCrop 与未命中红圈十字。"""

from __future__ import annotations

import functools
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .models import ScreenFrame

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/winfonts/CONSOLA.TTF",
)


@functools.lru_cache(maxsize=8)
def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _draw_badge(
    draw: ImageDraw.ImageDraw,
    cx: int,
    cy: int,
    text: str,
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    width: int,
    height: int,
    *,
    fill: tuple[int, int, int, int] = (15, 23, 42, 175),
    text_fill: tuple[int, int, int, int] = (255, 255, 255, 242),
) -> None:
    """在限定边界内绘制紧凑高对比度数字角标。"""
    bx = draw.textbbox((0, 0), text, font=font)
    tw, th = bx[2] - bx[0], bx[3] - bx[1]
    px = max(1, min(width - tw - 5, cx - tw // 2 - 2))
    py = max(1, min(height - th - 5, cy - th // 2 - 2))
    draw.rounded_rectangle([px, py, px + tw + 4, py + th + 3], radius=2, fill=fill)
    draw.text((px + 2, py + 1), text, font=font, fill=text_fill)


def draw_missed_crosshair(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    width: int,
    height: int,
    *,
    radius: int = 14,
    arm: int = 22,
) -> None:
    """在指定画布位置绘制高对比度红圈十字，标出未命中落点。"""
    cx = max(0, min(width - 1, int(x)))
    cy = max(0, min(height - 1, int(y)))
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(255, 255, 255), width=6)
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(255, 20, 20), width=3)
    draw.line((cx - arm, cy, cx + arm, cy), fill=(255, 20, 20), width=3)
    draw.line((cx, cy - arm, cx, cy + arm), fill=(255, 20, 20), width=3)


def render_axis_grid(img: Image.Image) -> Image.Image:
    """叠加 Axis-Grid v3 像素标尺（四边 50px/100px 对称刻度 + 中区低遮挡交点微标）。"""
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = base.size
    font = _load_font(10)
    mid_font = _load_font(9)

    for x in range(50, w, 50):
        is_major = (x % 100) == 0
        if is_major:
            draw.line([(x, 0), (x, h - 1)], fill=(0, 120, 255, 72), width=1)
            _draw_badge(draw, x, 22, str(x), font, w, h)
            _draw_badge(draw, x, h - 20, str(x), font, w, h)
        else:
            for y0 in range(0, h, 8):
                draw.line([(x, y0), (x, min(h - 1, y0 + 4))], fill=(0, 130, 255, 42), width=1)
            # x=50 移至状态栏边缘 y=11，避开左上角圆形返回键且保留 x=50 参照
            top_y = 11 if x == 50 else 22
            _draw_badge(draw, x, top_y, str(x), font, w, h, fill=(30, 64, 115, 145))
            _draw_badge(draw, x, h - 20, str(x), font, w, h, fill=(30, 64, 115, 145))

    for y in range(50, h, 50):
        is_major = (y % 100) == 0
        if is_major:
            draw.line([(0, y), (w - 1, y)], fill=(0, 120, 255, 72), width=1)
            _draw_badge(draw, 14, y, str(y), font, w, h)
            _draw_badge(draw, w - 14, y, str(y), font, w, h)
        else:
            for x0 in range(0, w, 8):
                draw.line([(x0, y), (min(w - 1, x0 + 4), y)], fill=(0, 130, 255, 42), width=1)
            _draw_badge(draw, 14, y, str(y), font, w, h, fill=(30, 64, 115, 145))
            _draw_badge(draw, w - 14, y, str(y), font, w, h, fill=(30, 64, 115, 145))

    # 画面中区轻量交点微标（如 518x768 下落在 100/250/400 x 300/500），消除跨半屏读取无框小字时的偏移
    mid_xs = (100, 250, 400) if w >= 480 else (round(w * 0.25), round(w * 0.5), round(w * 0.75))
    mid_ys = (300, 500) if h >= 620 else (round(h * 0.4), round(h * 0.65))
    mid_fill = (15, 23, 42, 95)
    mid_txt = (255, 255, 255, 195)
    for mx in mid_xs:
        for my in mid_ys:
            if 0 < mx < w - 30 and 0 < my < h - 20:
                _draw_badge(
                    draw,
                    mx + 18,
                    my - 9,
                    f"{mx},{my}",
                    mid_font,
                    w,
                    h,
                    fill=mid_fill,
                    text_fill=mid_txt,
                )

    return Image.alpha_composite(base, overlay).convert("RGB")


def annotate_missed_tap(jpeg_bytes: bytes, x: int, y: int) -> bytes:
    """在全屏截图副本上绘制红圈十字标注未命中的点击坐标。"""
    try:
        with Image.open(io.BytesIO(jpeg_bytes)) as opened:
            canvas = opened.convert("RGB")
        draw = ImageDraw.Draw(canvas)
        w, h = canvas.size
        draw_missed_crosshair(draw, x, y, w, h)
        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", quality=82, optimize=True)
        return buf.getvalue()
    except OSError:
        return jpeg_bytes


def render_zoom_crop(
    frame: ScreenFrame,
    focus_x: int,
    focus_y: int,
    *,
    missed_points: list[tuple[int, int]] | None = None,
    crop_width: int = 220,
    crop_height: int = 280,
    upscale: float = 2.4,
    quality: int = 82,
) -> tuple[bytes, tuple[int, int, int, int]]:
    """从原始高分辨率截图无损裁取局部区域并叠加全局坐标标尺（25px/50px 刻度）。"""
    iw, ih = max(1, frame.image_width), max(1, frame.image_height)
    cw = min(iw, max(60, crop_width))
    ch = min(ih, max(60, crop_height))
    fx = max(0, min(iw - 1, int(focus_x)))
    fy = max(0, min(ih - 1, int(focus_y)))
    x0 = max(0, min(iw - cw, fx - cw // 2))
    y0 = max(0, min(ih - ch, fy - ch // 2))
    x1, y1 = min(iw, x0 + cw), min(ih, y0 + ch)

    src_bytes = frame.raw_png or frame.jpeg_bytes
    try:
        with Image.open(io.BytesIO(src_bytes)) as opened:
            src_rgb = opened.convert("RGB")
    except OSError:
        return frame.jpeg_bytes, (0, 0, iw, ih)

    sw, sh = src_rgb.size
    sx0 = max(0, min(sw - 1, round(x0 * sw / iw)))
    sy0 = max(0, min(sh - 1, round(y0 * sh / ih)))
    sx1 = max(sx0 + 1, min(sw, round(x1 * sw / iw)))
    sy1 = max(sy0 + 1, min(sh, round(y1 * sh / ih)))

    up_w = max(120, round((x1 - x0) * upscale))
    up_h = max(120, round((y1 - y0) * upscale))
    crop = src_rgb.crop((sx0, sy0, sx1, sy1)).resize((up_w, up_h), Image.Resampling.LANCZOS)

    base = crop.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = _load_font(12)

    scale_x = up_w / max(1, x1 - x0)
    scale_y = up_h / max(1, y1 - y0)

    first_x = ((x0 + 24) // 25) * 25
    for gx in range(first_x, x1, 25):
        ux = round((gx - x0) * scale_x)
        is_major = (gx % 50) == 0
        draw.line([(ux, 0), (ux, up_h - 1)], fill=(0, 120, 255, 115 if is_major else 55), width=2 if is_major else 1)
        badge_fill = (15, 23, 42, 190) if is_major else (30, 64, 115, 150)
        _draw_badge(draw, ux, 10, str(gx), font, up_w, up_h, fill=badge_fill)
        _draw_badge(draw, ux, up_h - 12, str(gx), font, up_w, up_h, fill=badge_fill)

    first_y = ((y0 + 24) // 25) * 25
    for gy in range(first_y, y1, 25):
        uy = round((gy - y0) * scale_y)
        is_major = (gy % 50) == 0
        draw.line([(0, uy), (up_w - 1, uy)], fill=(0, 120, 255, 115 if is_major else 55), width=2 if is_major else 1)
        badge_fill = (15, 23, 42, 190) if is_major else (30, 64, 115, 150)
        _draw_badge(draw, 16, uy, str(gy), font, up_w, up_h, fill=badge_fill)
        _draw_badge(draw, up_w - 16, uy, str(gy), font, up_w, up_h, fill=badge_fill)

    merged = Image.alpha_composite(base, overlay).convert("RGB")
    if missed_points:
        miss_draw = ImageDraw.Draw(merged)
        for mx, my in missed_points:
            if x0 <= mx <= x1 and y0 <= my <= y1:
                ux = round((mx - x0) * scale_x)
                uy = round((my - y0) * scale_y)
                draw_missed_crosshair(miss_draw, ux, uy, up_w, up_h, radius=18, arm=28)

    buf = io.BytesIO()
    merged.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue(), (x0, y0, x1, y1)


def is_spacebar_narrow_cjk(image_bytes: bytes) -> bool:
    """根据空格键中央字样横向宽度判断 Gboard 当前是否处于窄汉字“拼音”布局。"""
    if not image_bytes:
        return False
    try:
        with Image.open(io.BytesIO(image_bytes)) as opened:
            gray = opened.convert("L")
    except OSError:
        return False

    w, h = gray.size
    if w < 100 or h < 100:
        return False

    x0, x1 = round(w * 0.44), round(w * 0.65)
    y0, y1 = round(h * 0.892), round(h * 0.922)
    cw, ch = x1 - x0, y1 - y0
    if cw <= 10 or ch <= 4:
        return False

    crop = gray.crop((x0, y0, x1, y1))
    buf = crop.tobytes()
    if not buf:
        return False
    bg = sorted(buf)[len(buf) // 2]

    xs: list[int] = []
    for row in range(ch):
        offset = row * cw
        for col in range(cw):
            if abs(buf[offset + col] - bg) > 45:
                xs.append(col)

    # 空白屏或无清晰标签时不误触发切换；"拼音"约占 3.7% 屏宽，"QWERTY"约占 8.3% 屏宽
    if len(xs) < 10:
        return False
    span_ratio = (max(xs) - min(xs)) / w
    return 0.012 <= span_ratio < 0.060
