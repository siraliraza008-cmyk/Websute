"""Image preparation and slide composition (Pillow + NumPy).

Turns downloaded product images into polished 16:9 / 9:16 slides:
blurred backdrop, contained product card with shadow, and title /
feature / call-to-action text overlays.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

log = logging.getLogger(__name__)

# Brand palette
AMAZON_ORANGE = (255, 153, 0)
DARK = (16, 18, 24)
WHITE = (255, 255, 255)
MUTED = (205, 210, 220)
GREEN = (34, 197, 94)

FALLBACK_FONTS = {
    "bold": ["assets/fonts/Poppins-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "extrabold": ["assets/fonts/Poppins-ExtraBold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "semibold": ["assets/fonts/Poppins-SemiBold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "medium": ["assets/fonts/Poppins-Medium.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
    "regular": ["assets/fonts/Poppins-Medium.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
}


def load_font(kind: str, size: int, repo_root: Path, overrides: dict[str, str] | None = None) -> ImageFont.FreeTypeFont:
    """Load a font by weight kind, falling back to system fonts."""
    candidates: list[Path] = []
    if overrides and kind in overrides:
        candidates.append(Path(overrides[kind]))
    for rel in FALLBACK_FONTS.get(kind, FALLBACK_FONTS["bold"]):
        p = Path(rel)
        candidates.append(p if p.is_absolute() else repo_root / p)
    for path in candidates:
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    log.warning("No font found for %s; using Pillow default bitmap font", kind)
    return ImageFont.load_default()


def open_image(path: Path) -> Image.Image:
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        # Flatten transparency onto white.
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, WHITE)
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    return img


def is_white_background(img: Image.Image) -> bool:
    """Heuristic: product shots on pure white studio background."""
    small = img.resize((64, 64))
    arr = np.asarray(small, dtype=np.float32)
    corners = np.concatenate([
        arr[:8, :8].reshape(-1, 3), arr[:8, -8:].reshape(-1, 3),
        arr[-8:, :8].reshape(-1, 3), arr[-8:, -8:].reshape(-1, 3),
    ])
    return bool(corners.mean() > 232 and corners.std() < 22)


def cover_crop(img: Image.Image, w: int, h: int) -> Image.Image:
    """Scale + center-crop to exactly w x h."""
    return ImageOps.fit(img, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))


def contain_fit(img: Image.Image, box_w: int, box_h: int) -> Image.Image:
    """Scale to fit inside box preserving aspect; returns the scaled image."""
    scale = min(box_w / img.width, box_h / img.height)
    new_size = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
    return img.resize(new_size, Image.Resampling.LANCZOS)


def make_backdrop(img: Image.Image, w: int, h: int, darken: float = 0.55) -> Image.Image:
    """Blurred, darkened full-bleed copy of an image with a soft vignette."""
    bg = cover_crop(img, w, h)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=max(18, int(min(w, h) * 0.035))))
    bg = ImageEnhance.Brightness(bg).enhance(darken)
    bg = ImageEnhance.Color(bg).enhance(1.15)
    # Vignette
    arr = np.asarray(bg, dtype=np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    cx, cy = w / 2.0, h / 2.0
    r = np.sqrt(((xx - cx) / cx) ** 2 + ((yy - cy) / cy) ** 2)
    mask = np.clip(1.0 - 0.38 * np.clip(r - 0.35, 0, None) ** 1.6, 0.0, 1.0)[..., None]
    arr = arr * mask
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def rounded_mask(size: tuple[int, int], radius: int) -> Image.Image:
    mask = Image.new("L", size, 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=255)
    return mask


def draw_shadowed_card(canvas: Image.Image, card: Image.Image, pos: tuple[int, int], radius: int = 36) -> None:
    """Paste a rounded card with a soft drop shadow onto canvas (in place)."""
    x, y = pos
    w, h = card.size
    mask = rounded_mask((w, h), radius)

    # Shadow layer
    pad = 60
    shadow = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    shadow_mask = Image.new("L", shadow.size, 0)
    shadow_mask.paste(mask, (pad, pad))
    shadow_mask = shadow_mask.filter(ImageFilter.GaussianBlur(radius=28))
    shadow_col = Image.new("RGBA", shadow.size, (0, 0, 0, 150))
    shadow = Image.composite(shadow_col, shadow, shadow_mask)
    canvas.paste(shadow, (x - pad, y - pad), shadow)

    card_rgba = card.convert("RGBA")
    card_rgba.putalpha(mask)
    canvas.paste(card_rgba, (x, y), card_rgba)


def _wrap(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    max_lines: int,
) -> tuple[list[str], bool]:
    """Word-wrap; returns (lines, truncated)."""
    words = text.split()
    lines: list[str] = []
    truncated = False
    while words and len(lines) < max_lines:
        line = words.pop(0)
        while words:
            trial = f"{line} {words[0]}"
            if draw.textlength(trial, font=font) <= max_width:
                line = trial
                words.pop(0)
            else:
                break
        # A single word wider than the line: hard-break it.
        while draw.textlength(line, font=font) > max_width and len(line) > 1:
            cut = len(line)
            while cut > 1 and draw.textlength(line[:cut], font=font) > max_width:
                cut -= 1
            lines.append(line[:cut])
            line = line[cut:]
            if len(lines) >= max_lines:
                truncated = True
                break
        if len(lines) >= max_lines:
            if line:
                lines[-1] = lines[-1] + line
            break
        lines.append(line)
    if words:
        truncated = True
    if truncated and lines:
        last = lines[-1]
        while draw.textlength(last + "\u2026", font=font) > max_width and len(last) > 1:
            last = last[:-1].rstrip()
        lines[-1] = last + "\u2026"
    return lines, truncated


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int, max_lines: int = 3) -> list[str]:
    """Word-wrap text into at most max_lines lines, ellipsizing the last."""
    return _wrap(draw, text, font, max_width, max_lines)[0]


def display_title(title: str, max_len: int = 68) -> str:
    """A clean short product name for on-screen use.

    Amazon titles are keyword-stuffed ("... with 12W Stereo Sound, 24-Hour
    Playtime, IPX7 Waterproof ..."). Cut at the first meaningful separator so
    the headline stays readable: "Anker Soundcore 2 Portable Bluetooth Speaker".
    """
    t = re.sub(r"\s+", " ", title or "").strip()
    if len(t) <= max_len:
        return t
    low = t.lower()
    for sep in (" with ", " - ", " | ", " \u2013 ", ", ", "  "):
        idx = low.find(sep)
        if idx >= 12:
            cand = t[:idx].strip(" -,|")
            if 8 < len(cand) <= max_len:
                return cand
    cut = t[:max_len].rstrip()
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" -,|")


def short_feature(feature: str, max_len: int = 88) -> str:
    """Trim a long feature bullet to its headline clause for the on-screen chip."""
    f = re.sub(r"\s+", " ", feature or "").strip()
    if len(f) <= max_len:
        return f
    for sep in (":", " \u2013 ", " - ", ";", ","):
        idx = f.find(sep)
        if 14 <= idx <= max_len:
            return f[:idx].strip(" ,;:-")
    cut = f[:max_len].rstrip()
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut


def fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    kind: str,
    base_size: int,
    max_width: int,
    max_lines: int,
    repo_root: Path,
    fonts: dict[str, str] | None = None,
    min_scale: float = 0.62,
) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    """Auto-shrink the font until the text fits max_lines without truncation."""
    best: tuple[ImageFont.FreeTypeFont, list[str]] | None = None
    size = int(base_size)
    floor = max(14, int(base_size * min_scale))
    while size >= floor:
        font = load_font(kind, size, repo_root, fonts)
        lines, truncated = _wrap(draw, text, font, max_width, max_lines)
        if not truncated:
            return font, lines
        best = (font, lines)
        size = int(size * 0.88)
    assert best is not None
    return best


def draw_text_block(
    draw: ImageDraw.ImageDraw,
    lines: Sequence[str],
    font: ImageFont.FreeTypeFont,
    xy: tuple[int, int],
    fill: tuple[int, int, int],
    line_spacing: float = 1.22,
    shadow: bool = True,
) -> int:
    """Draw wrapped lines and return the y coordinate after the block."""
    x, y = xy
    ascent, descent = font.getmetrics()
    line_h = int((ascent + descent) * line_spacing)
    for line in lines:
        if shadow:
            draw.text((x + 2, y + 3), line, font=font, fill=(0, 0, 0, 160))
        draw.text((x, y), line, font=font, fill=fill)
        y += line_h
    return y


def draw_pill(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    bg: tuple[int, int, int] = AMAZON_ORANGE,
    fg: tuple[int, int, int] = DARK,
    pad_x: int = 26,
    pad_y: int = 12,
) -> tuple[int, int]:
    """Draw a rounded pill label; returns its (width, height)."""
    tw = draw.textlength(text, font=font)
    ascent, descent = font.getmetrics()
    th = ascent + descent
    w = int(tw + pad_x * 2)
    h = int(th + pad_y * 2)
    x, y = xy
    draw.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, fill=bg)
    draw.text((x + pad_x, y + pad_y - 2), text, font=font, fill=fg)
    return w, h


def draw_stars(draw: ImageDraw.ImageDraw, xy: tuple[int, int], rating: float, size: int, fill: tuple[int, int, int] = AMAZON_ORANGE) -> int:
    """Draw a 5-star rating row; returns total width."""
    x, y = xy
    for i in range(5):
        # Filled proportion for this star.
        frac = max(0.0, min(1.0, rating - i))
        cx = x + i * int(size * 1.15)
        cy = y + size // 2
        r = size // 2
        pts = []
        for k in range(10):
            ang = -np.pi / 2 + k * np.pi / 5
            rad = r if k % 2 == 0 else r * 0.45
            pts.append((cx + rad * np.cos(ang), cy + rad * np.sin(ang)))
        if frac > 0.05:
            draw.polygon(pts, fill=fill if frac >= 0.75 else (255, 200, 120))
        else:
            draw.polygon(pts, fill=(110, 115, 125))
    return int(5 * size * 1.15)


def format_count(n: int | None) -> str:
    if not n:
        return ""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def _bottom_scrim(img: Image.Image, height_frac: float = 0.42, strength: int = 235) -> Image.Image:
    """Dark gradient at the bottom so text over photos stays readable."""
    w, h = img.size
    grad = np.zeros((h, w, 4), dtype=np.uint8)
    start = int(h * (1 - height_frac))
    alpha = np.linspace(0, strength, h - start) ** 1.15
    alpha = np.clip(alpha, 0, 255)
    grad[start:, :, 3] = alpha[:, None].astype(np.uint8)
    grad[start:, :, 0:3] = 8
    overlay = Image.fromarray(grad, "RGBA")
    out = img.convert("RGBA")
    out.alpha_composite(overlay)
    return out.convert("RGB")


def _scrim(img: Image.Image, height_frac: float = 0.30, strength: int = 215) -> Image.Image:
    """Dark gradient at the bottom so overlaid text stays readable."""
    w, h = img.size
    grad = np.zeros((h, w, 4), dtype=np.uint8)
    start_y = int(h * (1 - height_frac))
    ys = np.linspace(0, 1, h - start_y)
    alpha = np.clip(strength * ys**1.35, 0, 255).astype(np.uint8)
    grad[start_y:, :, 3] = alpha[:, None]
    grad[start_y:, :, 0:3] = 8
    overlay = Image.fromarray(grad, "RGBA")
    out = img.convert("RGBA")
    out.alpha_composite(overlay)
    return out.convert("RGB")


def _vote_card(canvas: Image.Image, img: Image.Image, w: int, h: int, vertical: bool, anchor_y: float = 0.46) -> tuple[int, int, int, int]:
    """Draw the product image as a contained, shadowed card. Returns its box."""
    box_w = int(w * (0.86 if vertical else 0.56))
    box_h = int(h * (0.50 if vertical else 0.62))
    card_img = contain_fit(img, box_w, box_h)
    if is_white_background(img):
        card = _product_stage(card_img)
    else:
        card = card_img.convert("RGB")
    radius = max(16, int(min(card.size) * 0.032))
    x = (w - card.width) // 2
    y = int(h * anchor_y) - card.height // 2
    y = max(int(h * 0.10), min(y, int(h * (0.52 if not vertical else 0.56))))
    draw_shadowed_card(canvas, card, (x, y), radius=radius)
    return x, y, card.width, card.height



def _product_stage(card_img: Image.Image) -> Image.Image:
    """Off-white studio stage for a white-background product shot.

    Pure-white products on a pure-white card vanish; a very light neutral
    backdrop plus a hairline border keeps the product silhouette readable.
    """
    w, h = card_img.size
    grad = np.zeros((h, w, 3), dtype=np.float32)
    top = np.array([246, 247, 250], dtype=np.float32)
    bottom = np.array([228, 231, 237], dtype=np.float32)
    for y in range(h):
        t = y / max(h - 1, 1)
        grad[y, :, :] = top * (1 - t) + bottom * t
    card = Image.fromarray(grad.astype(np.uint8), "RGB")
    # Paste product with a soft multiply so near-white product edges stay visible.
    prod = card_img.convert("RGB")
    card.paste(prod, (0, 0))
    d = ImageDraw.Draw(card)
    d.rectangle([0, 0, w - 1, h - 1], outline=(203, 208, 217), width=2)
    return card


def compose_slide(
    src_path: Path,
    width: int,
    height: int,
    repo_root: Path,
    *,
    index: int = 1,
    title: str = "",
    feature: str | None = None,
    price: str | None = None,
    rating: float | None = None,
    review_count: int | None = None,
    badge: str | None = None,
    fonts: dict[str, str] | None = None,
    show_title: bool = True,
    slide_no: int | None = None,
    slide_total: int | None = None,
    layer: str = "both",
) -> Image.Image:
    """Create a product slide.

    ``layer``:
      * "both"    — flattened RGB slide (previews, tests)
      * "base"    — photo + card + scrim only (this is what the Ken Burns
                    zoom animates; no text, so zooming can't crop letters)
      * "overlay" — transparent RGBA layer with badge, feature chip, title
                    and stats, composited statically on top of the moving
                    base frame by ffmpeg.
    """
    img = open_image(src_path)
    vertical = height > width
    canvas = make_backdrop(img, width, height, darken=0.50)
    pad = int(min(width, height) * 0.045)

    _, _, _, card_bottom = _vote_card(canvas, img, width, height, vertical, anchor_y=0.43)
    if layer in ("both", "base"):
        if layer == "base":
            # Base layer is what the Ken Burns zoom animates: photo + card
            # only. The scrim + text go in the static overlay so nothing
            # darkens twice and the gradient edge never moves with the zoom.
            return canvas
        canvas = _scrim(canvas, 0.34 if not vertical else 0.36, 225)
        draw = ImageDraw.Draw(canvas, "RGBA")
    else:
        canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        grad = np.zeros((height, width, 4), dtype=np.uint8)
        start_y = int(height * (1 - (0.34 if not vertical else 0.36)))
        ys = np.linspace(0, 1, height - start_y)
        grad[start_y:, :, 3] = np.clip(225 * ys**1.35, 0, 255).astype(np.uint8)[:, None]
        grad[start_y:, :, 0:3] = 8
        canvas = Image.alpha_composite(canvas, Image.fromarray(grad, "RGBA"))
        draw = ImageDraw.Draw(canvas, "RGBA")

    # --- Top row: badge pill (left) + slide counter (right) -----------------
    f_badge = load_font("bold", max(18, int(height * (0.023 if not vertical else 0.020))), repo_root, fonts)
    draw_pill(draw, (pad, pad), (badge or "AMAZON BEST SELLER").upper(), f_badge)
    if slide_no and slide_total:
        f_cnt = load_font("semibold", max(16, int(height * (0.021 if not vertical else 0.018))), repo_root, fonts)
        cnt = f"{slide_no}/{slide_total}"
        cw = draw.textlength(cnt, font=f_cnt)
        ch = f_cnt.getmetrics()[0] + f_cnt.getmetrics()[1]
        bx = width - pad - int(cw) - 26
        draw.rounded_rectangle([bx, pad, bx + int(cw) + 26, pad + ch + 14], radius=(ch + 14) // 2, fill=(16, 18, 24, 190))
        draw.text((bx + 13, pad + 4), cnt, font=f_cnt, fill=MUTED)

    # --- Bottom block --------------------------------------------------------
    x0 = pad
    y_bottom = height - pad

    f_meta = load_font("semibold", max(20, int(height * (0.026 if not vertical else 0.022))), repo_root, fonts)
    ascent, descent = f_meta.getmetrics()
    meta_h = ascent + descent
    meta_y = y_bottom - meta_h
    x = x0
    if rating:
        star_size = int(meta_h * 0.92)
        draw_stars(draw, (x, meta_y + (meta_h - star_size) // 2), rating, star_size)
        x += int(5 * star_size * 1.15) + 12
        txt = f"{rating:.1f}"
        draw.text((x, meta_y), txt, font=f_meta, fill=AMAZON_ORANGE)
        x += int(draw.textlength(txt, font=f_meta)) + 22
    if price:
        draw.text((x, meta_y), price, font=f_meta, fill=WHITE)
        x += int(draw.textlength(price, font=f_meta)) + 22
    if review_count:
        txt = f"{format_count(review_count)} ratings"
        draw.text((x, meta_y), txt, font=f_meta, fill=MUTED)

    # Feature chip sits in the bottom text stack, above the stats row.
    if feature:
        f_feat = load_font("semibold", max(20, int(height * (0.028 if not vertical else 0.024))), repo_root, fonts)
        chip = short_feature(feature, max_len=74 if not vertical else 58)
        asc, desc = f_feat.getmetrics()
        chip_h = asc + desc + 22
        max_chip_w = width - pad * 2
        while draw.textlength(chip, font=f_feat) + 52 > max_chip_w and len(chip) > 12:
            chip = chip[:-2]
        chip_w = int(draw.textlength(chip, font=f_feat)) + 52
        cy = meta_y - int(height * 0.026) - chip_h
        draw.rounded_rectangle(
            [x0, cy, x0 + min(chip_w, max_chip_w), cy + chip_h],
            radius=16, fill=(16, 18, 24, 228), outline=(255, 153, 0, 255), width=2,
        )
        draw.text((x0 + 26, cy + 11), chip, font=f_feat, fill=WHITE)

    if show_title and title:
        title_text = display_title(title, max_len=70)
        base = int(height * (0.044 if not vertical else 0.032))
        f_title, lines = fit_text(draw, title_text, "bold", base, width - pad * 2, 2, repo_root, fonts)
        ascent, descent = f_title.getmetrics()
        line_h = int((ascent + descent) * 1.18)
        block_h = line_h * len(lines)
        anchor_y = meta_y - int(height * 0.026) - (chip_h if feature else 0) - int(height * 0.022)
        title_y = anchor_y - block_h
        draw_text_block(draw, lines, f_title, (x0, title_y), WHITE, shadow=True)

    return canvas


def compose_intro(
    src_path: Path,
    width: int,
    height: int,
    repo_root: Path,
    *,
    title: str,
    rank: int | None = None,
    rating: float | None = None,
    review_count: int | None = None,
    price: str | None = None,
    fonts: dict[str, str] | None = None,
    layer: str = "both",
) -> Image.Image:
    """Opening title card. Supports base/overlay/both layering (see compose_slide)."""
    img = open_image(src_path)
    vertical = height > width
    canvas = make_backdrop(img, width, height, darken=0.32)
    pad = int(min(width, height) * 0.06)

    # Dark wash across the whole frame (dimmed backdrop only; the product card
    # and text are drawn after it so they stay crisp).
    if not vertical:
        grad = np.zeros((height, width, 4), dtype=np.uint8)
        xs = np.linspace(0, 1, width)
        alpha = np.clip(225 * (1 - xs) ** 1.25, 0, 235) + 45
        grad[..., 3] = np.clip(alpha, 0, 235).astype(np.uint8)[None, :]
        grad[..., 0:3] = 8
        wash = Image.fromarray(grad, "RGBA")
    else:
        wash = Image.new("RGBA", (width, height), (6, 8, 14, 105))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), wash).convert("RGB")
    if layer == "base":
        return canvas
    if layer == "overlay":
        canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas, "RGBA")
    else:
        draw = ImageDraw.Draw(canvas, "RGBA")

    # Product card on the right (or top in vertical).
    if vertical:
        box_w, box_h = int(width * 0.68), int(height * 0.31)
        card_img = contain_fit(img, box_w, box_h)
        card = _product_stage(card_img) if is_white_background(img) else card_img
        pos = ((width - card.width) // 2, int(height * 0.09))
        text_y = int(height * 0.46)
    else:
        box_w, box_h = int(width * 0.42), int(height * 0.62)
        card_img = contain_fit(img, box_w, box_h)
        card = _product_stage(card_img) if is_white_background(img) else card_img
        pos = (width - card.width - pad, int(height * 0.48) - card.height // 2)
        text_y = pad
    draw_shadowed_card(canvas, card, pos, radius=max(16, int(min(card.size) * 0.03)))
    draw = ImageDraw.Draw(canvas, "RGBA")

    text_w = int(width * (0.88 if vertical else 0.50))
    x0 = pad

    # Badge pill
    f_pill = load_font("bold", max(20, int(height * (0.027 if not vertical else 0.021))), repo_root, fonts)
    pill_text = f"AMAZON BEST SELLER  #{rank}" if rank else "AMAZON BEST SELLER"
    _, ph = draw_pill(draw, (x0, text_y), pill_text, f_pill)
    y = text_y + ph + int(height * 0.03)

    # Headline: clean product name, auto-fitted so it never clips.
    headline = display_title(title, max_len=64)
    base = int(height * (0.072 if not vertical else 0.046))
    f_title, lines = fit_text(draw, headline, "extrabold", base, text_w, 3, repo_root, fonts)
    y = draw_text_block(draw, lines, f_title, (x0, y), WHITE, line_spacing=1.12, shadow=True)
    y += int(height * 0.022)

    # Rating + ratings count
    if rating:
        f_meta = load_font("semibold", max(20, int(height * (0.028 if not vertical else 0.022))), repo_root, fonts)
        ascent, descent = f_meta.getmetrics()
        rh = ascent + descent
        s = int(rh * 0.92)
        draw_stars(draw, (x0, y + (rh - s) // 2), rating, s)
        tx = x0 + int(5 * s * 1.15) + 14
        draw.text((tx, y), f"{rating:.1f}", font=f_meta, fill=AMAZON_ORANGE)
        if review_count:
            tx += int(draw.textlength(f"{rating:.1f}", font=f_meta)) + 16
            draw.text((tx, y), f"\u00b7 {format_count(review_count)} ratings", font=f_meta, fill=MUTED)
        y += rh + int(height * 0.016)

    if price:
        f_price = load_font("extrabold", max(24, int(height * (0.044 if not vertical else 0.032))), repo_root, fonts)
        draw.text((x0, y), price, font=f_price, fill=WHITE)
        y += int(f_price.getmetrics()[0] + f_price.getmetrics()[1]) + int(height * 0.008)

    f_hint = load_font("medium", max(16, int(height * (0.020 if not vertical else 0.017))), repo_root, fonts)
    hint = "Product link in description"
    draw.text((x0, height - pad - (f_hint.getmetrics()[0] + f_hint.getmetrics()[1])), hint, font=f_hint, fill=MUTED)
    return canvas


def compose_outro(
    src_path: Path,
    width: int,
    height: int,
    repo_root: Path,
    *,
    title: str,
    link_text: str,
    price: str | None = None,
    fonts: dict[str, str] | None = None,
    layer: str = "both",
) -> Image.Image:
    """Closing call-to-action card. Supports base/overlay/both layering."""
    img = open_image(src_path)
    vertical = height > width
    canvas = make_backdrop(img, width, height, darken=0.26)
    shade = Image.new("RGBA", (width, height), (6, 8, 12, 120 if not vertical else 135))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), shade).convert("RGB")
    if layer == "base":
        return canvas
    if layer == "overlay":
        canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))

    panel_w = int(width * (0.88 if vertical else 0.72))
    panel_h = int(height * (0.66 if vertical else 0.72))
    px = (width - panel_w) // 2
    py = (height - panel_h) // 2
    panel = Image.new("RGBA", (panel_w, panel_h), (0, 0, 0, 0))
    ImageDraw.Draw(panel).rounded_rectangle(
        [0, 0, panel_w - 1, panel_h - 1], radius=42, fill=(14, 16, 22, 234), outline=(255, 153, 0, 255), width=4
    )
    canvas.paste(panel, (px, py), panel)
    draw = ImageDraw.Draw(canvas, "RGBA")

    cx = width // 2
    inner_w = panel_w - 110

    f_head = load_font("extrabold", max(26, int(height * (0.056 if not vertical else 0.042))), repo_root, fonts)
    head = "GET IT NOW"
    hw = draw.textlength(head, font=f_head)
    draw.text((cx - hw / 2, py + int(panel_h * 0.07)), head, font=f_head, fill=AMAZON_ORANGE)
    y = py + int(panel_h * 0.07) + int((f_head.getmetrics()[0] + f_head.getmetrics()[1]) * 1.5)

    head_name = display_title(title, max_len=52)
    base = int(height * (0.036 if not vertical else 0.030))
    f_title, lines = fit_text(draw, head_name, "bold", base, inner_w, 2, repo_root, fonts)
    lh = int((f_title.getmetrics()[0] + f_title.getmetrics()[1]) * 1.2)
    for line in lines:
        lw = draw.textlength(line, font=f_title)
        draw.text((cx - lw / 2, y), line, font=f_title, fill=WHITE)
        y += lh
    y += int(height * 0.02)

    if price:
        f_price = load_font("extrabold", max(26, int(height * (0.050 if not vertical else 0.038))), repo_root, fonts)
        pw = draw.textlength(price, font=f_price)
        draw.text((cx - pw / 2, y), price, font=f_price, fill=GREEN)
        y += int((f_price.getmetrics()[0] + f_price.getmetrics()[1]) * 1.25)

    f_link = load_font("bold", max(20, int(height * (0.032 if not vertical else 0.024))), repo_root, fonts)
    link = f"LINK IN DESCRIPTION  \u00b7  {link_text}"
    ascent, descent = f_link.getmetrics()
    lh2 = ascent + descent
    pill_h = lh2 + 34
    max_pill = panel_w - 80
    txt = link
    while draw.textlength(txt, font=f_link) > max_pill - 56 and len(txt) > 10:
        txt = txt[:-2]
    tw = draw.textlength(txt, font=f_link)
    pill_w = int(tw + 56)
    bx = cx - pill_w // 2
    by = py + panel_h - pill_h - int(panel_h * 0.14)
    draw.rounded_rectangle([bx, by, bx + pill_w, by + pill_h], radius=pill_h // 2, fill=AMAZON_ORANGE)
    draw.text((cx - tw / 2, by + 14), txt, font=f_link, fill=DARK)

    f_small = load_font("medium", max(15, int(height * (0.019 if not vertical else 0.015))), repo_root, fonts)
    note = "As an Amazon Associate I earn from qualifying purchases."
    nw = draw.textlength(note, font=f_small)
    if nw > panel_w - 60:
        note = "Amazon Associate \u2014 earns from qualifying purchases."
        nw = draw.textlength(note, font=f_small)
    draw.text((cx - nw / 2, py + panel_h - int(panel_h * 0.085)), note, font=f_small, fill=MUTED)
    return canvas


def save_jpeg(img: Image.Image, path: Path, quality: int = 92) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", quality=quality, optimize=True, progressive=True)
    return path


def make_youtube_thumbnail(slide_image: Image.Image, out_path: Path, width: int = 1280, height: int = 720) -> Path:
    """Build a 16:9 YouTube thumbnail (must be <=2MB)."""
    thumb = cover_crop(slide_image, width, height)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    thumb.save(out_path, "JPEG", quality=88, optimize=True, progressive=True)
    return out_path
