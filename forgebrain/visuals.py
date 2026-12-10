"""Identidade visual ForgeBrain BR: cartões de fallback, logo circular e marca d'água."""

from __future__ import annotations

import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .config import BANNER_PATH, LOGO_CIRCLE_PATH, LOGO_PATH
from .security import safe_color

BRAND_BG = "#0B1120"
BRAND_GRID = "#131E36"
BRAND_ACCENT = "#F59E0B"


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def make_circle_logo(src: Path = LOGO_PATH, dest: Path = LOGO_CIRCLE_PATH, size: int = 512,
                     ring_hex: str = BRAND_ACCENT) -> Path | None:
    """Gera versão circular com anel na cor da marca (usada na UI e como marca d'água)."""
    if not src.exists():
        return None
    if dest.exists() and dest.stat().st_mtime >= src.stat().st_mtime:
        return dest
    scale = 4
    big = size * scale
    img = ImageOps.fit(Image.open(src).convert("RGB"), (big, big), Image.LANCZOS)
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
    out = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    ring = int(big * 0.035)
    ImageDraw.Draw(out).ellipse((ring // 2, ring // 2, big - ring // 2, big - ring // 2), outline=ring_hex, width=ring)
    out.resize((size, size), Image.LANCZOS).save(dest)
    return dest


def make_watermark(out_png: Path, video_width: int, video_height: int, opacity: float = 0.88) -> Path | None:
    """Marca d'água circular do canal com CTA 'Seguir @ForgeBrainBR' para sobrepor no vídeo."""
    logo = make_circle_logo()
    if not logo:
        return None
    vertical = video_height > video_width
    side = int(min(video_width, video_height) * (0.11 if vertical else 0.095))
    limg = Image.open(logo).convert("RGBA").resize((side, side), Image.LANCZOS)

    font = _load_font(max(15, int(side * 0.16)))
    label = "SEGUIR CANAL"
    dummy = Image.new("RGBA", (10, 10))
    tb = ImageDraw.Draw(dummy).textbbox((0, 0), label, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    pill_w = max(side, tw + 20)
    pill_h = th + 12
    total_w = max(side, pill_w)
    total_h = side + 8 + pill_h

    canvas = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
    canvas.paste(limg, ((total_w - side) // 2, 0), limg)
    draw = ImageDraw.Draw(canvas)
    px0 = (total_w - pill_w) // 2
    py0 = side + 6
    draw.rounded_rectangle(
        [(px0, py0), (px0 + pill_w - 1, py0 + pill_h - 1)],
        radius=pill_h // 2,
        fill=(11, 17, 32, 220),
        outline=(245, 158, 11, 240),
        width=2,
    )
    draw.text((px0 + (pill_w - tw) // 2, py0 + 4), label, font=font, fill=(248, 250, 252, 255))

    alpha = canvas.getchannel("A").point(lambda a: int(a * opacity))
    canvas.putalpha(alpha)
    canvas.save(out_png)
    return out_png


def create_fallback_card(title: str, subtitle: str, out_png: Path, width: int = 1920, height: int = 1080,
                         accent_hex: str = BRAND_ACCENT, include_logo: bool = True) -> Path:
    """Cartão dark-tech com identidade ForgeBrain BR para cenas sem mídia."""
    accent = safe_color(accent_hex)
    img = Image.new("RGB", (width, height), BRAND_BG)
    draw = ImageDraw.Draw(img)
    for x in range(0, width, 80):
        draw.line([(x, 0), (x, height)], fill=BRAND_GRID, width=1)
    for y in range(0, height, 80):
        draw.line([(0, y), (width, y)], fill=BRAND_GRID, width=1)

    vertical = height > width
    margin = 90 if vertical else 140

    logo = make_circle_logo() if include_logo else None
    badge_x = margin
    if logo:
        lsize = 96 if vertical else 84
        limg = Image.open(logo).convert("RGBA").resize((lsize, lsize), Image.LANCZOS)
        img.paste(limg, (margin, margin - 12), limg)
        badge_x = margin + lsize + 20

    badge_font = _load_font(34 if vertical else 30)
    draw.rounded_rectangle([(badge_x, margin), (badge_x + 360, margin + 62)], radius=12,
                           fill="#1E293B", outline=accent, width=3)
    draw.text((badge_x + 24, margin + 12), "FORGEBRAIN BR", font=badge_font, fill=accent)

    title_font = _load_font(72 if vertical else 78)
    draw.multiline_text((margin, int(height * 0.34)), textwrap.fill(title.upper(), width=18 if vertical else 28),
                        font=title_font, fill="#F8FAFC", spacing=18)
    if subtitle:
        sub_font = _load_font(40 if vertical else 38)
        draw.multiline_text((margin, int(height * 0.62)), textwrap.fill(subtitle, width=32 if vertical else 52),
                            font=sub_font, fill="#94A3B8", spacing=12)
    draw.rectangle([(margin, height - 110), (width - margin, height - 102)], fill=accent)
    img.save(out_png)
    return out_png


def create_intro_card(out_png: Path, width: int = 1920, height: int = 1080) -> Path:
    """Cria a tela de abertura oficial apresentando o canal ForgeBrain BR."""
    img = Image.new("RGB", (width, height), "#04070D")
    draw = ImageDraw.Draw(img)
    vertical = height > width

    if BANNER_PATH.exists():
        banner = Image.open(BANNER_PATH).convert("RGB")
        target_w = int(width * (0.90 if vertical else 0.72))
        ratio = target_w / banner.width
        target_h = int(banner.height * ratio)
        banner_rs = banner.resize((target_w, target_h), Image.LANCZOS)
        x = (width - target_w) // 2
        y = (height - target_h) // 2 - (40 if vertical else 20)
        img.paste(banner_rs, (x, y))
        sub_y = y + target_h + 36
    else:
        logo = make_circle_logo()
        if logo:
            lsize = 240 if vertical else 280
            limg = Image.open(logo).convert("RGBA").resize((lsize, lsize), Image.LANCZOS)
            img.paste(limg, ((width - lsize) // 2, int(height * 0.28)), limg)
        sub_y = int(height * 0.65)

    sub_font = _load_font(34 if vertical else 30)
    tag = "SEGUIR O CANAL · youtube.com/@ForgeBrainBR"
    bbox = draw.textbbox((0, 0), tag, font=sub_font)
    tw = bbox[2] - bbox[0]
    draw.text(((width - tw) // 2, sub_y), tag, font=sub_font, fill=BRAND_ACCENT)
    img.save(out_png)
    return out_png
