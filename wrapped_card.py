"""Vertical 1080x1350 Monthly/Yearly listening summary card generator (PNG)."""
import io

from PIL import Image, ImageDraw

import share

W, H = 1080, 1350


def _parse_hex(hex_color: str) -> tuple[int, int, int]:
    s = (hex_color or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) == 6:
        try:
            return tuple(int(s[i : i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            pass
    return (181, 239, 74)


def _hours_text(seconds: int) -> str:
    h = int(seconds // 3600)
    m = int(round((seconds % 3600) / 60))
    if h:
        return f"{h} h {m} min"
    return f"{max(1, m)} min" if seconds else "0 min"


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> str:
    s = str(text or "").strip()
    if draw.textlength(s, font=font) <= max_w:
        return s
    while len(s) > 1 and draw.textlength(s + "…", font=font) > max_w:
        s = s[:-1]
    return (s + "…") if s else ""


def _rounded_cover(cover_bytes: bytes | None, size: int, accent: tuple[int, int, int], fallback_letter: str) -> Image.Image:
    out = Image.new("RGBA", (size, size), (28, 34, 30, 255))
    if cover_bytes:
        try:
            img = Image.open(io.BytesIO(cover_bytes)).convert("RGB")
            img = img.resize((size, size), Image.Resampling.LANCZOS)
            out.paste(img, (0, 0))
        except Exception:
            cover_bytes = None
    if not cover_bytes:
        draw = ImageDraw.Draw(out)
        r, g, b = accent
        draw.rectangle((0, 0, size, size), fill=(max(18, r // 4), max(22, g // 4), max(20, b // 4), 255))
        f_big = share._font(size // 2, bold=True)
        tw = draw.textlength(fallback_letter, font=f_big)
        draw.text(((size - tw) / 2, size * 0.2), fallback_letter, fill=(240, 245, 240, 255), font=f_big)

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=28, fill=255)
    out.putalpha(mask)
    return out


def render_wrapped_card(summary: dict, period: str = "month", accent_hex: str = "#b5ef4a", cover_bytes: bytes | None = None) -> bytes:
    """Render a vertical 1080x1350 editorial Wrapped card as PNG bytes."""
    accent = _parse_hex(accent_hex)
    r, g, b = accent
    img = Image.new("RGB", (W, H), (11, 15, 12))
    draw = ImageDraw.Draw(img, "RGBA")

    # Subtle layered editorial glow using the active Burdamix theme color
    draw.ellipse((-180, -220, 780, 620), fill=(r, g, b, 34))
    draw.ellipse((420, 820, 1280, 1520), fill=(r, g, b, 24))

    f_tag = share._font(24, bold=True)
    f_title = share._font(58, bold=True)
    f_sub = share._font(28)
    f_stat = share._font(44, bold=True)
    f_label = share._font(22)
    f_h2 = share._font(28, bold=True)
    f_hero = share._font(40, bold=True)
    f_row = share._font(28, bold=True)
    f_row_sub = share._font(22)

    heading = "TU RESUMEN DEL AÑO" if period == "year" else "TU RESUMEN DEL MES"
    draw.text((76, 72), "BURDAMIX", fill=(*accent, 255), font=f_tag)
    draw.text((76, 114), heading, fill=(244, 247, 244), font=f_title)
    draw.text((76, 188), "Tu música, en tu dispositivo.", fill=(162, 174, 166), font=f_sub)

    # 3 metric tiles across top
    plays = int((summary or {}).get("plays") or 0)
    seconds = int((summary or {}).get("seconds") or 0)
    streak = int((summary or {}).get("streak") or 0)
    tiles = [
        ("TIEMPO", _hours_text(seconds)),
        ("ESCUCHAS", str(plays)),
        ("RACHA", f"{streak} d" if streak else "—"),
    ]
    tile_w, tile_h, gap = 292, 138, 26
    y_tile = 262
    for idx, (lbl, val) in enumerate(tiles):
        x0 = 76 + idx * (tile_w + gap)
        draw.rounded_rectangle((x0, y_tile, x0 + tile_w, y_tile + tile_h), radius=24, fill=(24, 30, 26, 235), outline=(255, 255, 255, 22), width=2)
        draw.text((x0 + 24, y_tile + 24), lbl, fill=(154, 166, 158), font=f_label)
        draw.text((x0 + 24, y_tile + 62), _fit_text(draw, val, f_stat, tile_w - 44), fill=(246, 250, 246), font=f_stat)

    # Featured #1 artist spotlight
    artists = (summary or {}).get("artists") or []
    top_artist = artists[0] if artists else {"artist": "Sin artista todavía", "plays": 0, "seconds": 0}
    y_spot = 438
    draw.rounded_rectangle((76, y_spot, W - 76, y_spot + 236), radius=28, fill=(22, 29, 24, 240), outline=(*accent, 95), width=2)
    letter = (top_artist.get("artist") or "♪").strip()[:1].upper() or "♪"
    art_img = _rounded_cover(cover_bytes, 180, accent, letter)
    img.paste(art_img, (104, y_spot + 28), art_img)

    draw.text((314, y_spot + 34), "ARTISTA PRINCIPAL", fill=(*accent, 255), font=f_tag)
    draw.text((314, y_spot + 74), _fit_text(draw, top_artist.get("artist") or "—", f_hero, W - 410), fill=(246, 250, 246), font=f_hero)
    art_meta = f"{int(top_artist.get('plays') or 0)} escuchas · {_hours_text(int(top_artist.get('seconds') or 0))}"
    draw.text((314, y_spot + 134), _fit_text(draw, art_meta, f_sub, W - 410), fill=(172, 184, 176), font=f_sub)

    # Top 5 songs panel
    y_songs = 714
    draw.rounded_rectangle((76, y_songs, W - 76, 1246), radius=28, fill=(20, 25, 22, 235), outline=(255, 255, 255, 20), width=2)
    draw.text((108, y_songs + 30), "TOP CANCIONES", fill=(*accent, 255), font=f_tag)

    songs = ((summary or {}).get("songs") or [])[:5]
    if not songs:
        draw.text((108, y_songs + 96), "Escucha canciones en tu biblioteca para llenar tu top.", fill=(160, 170, 163), font=f_sub)
    else:
        row_y = y_songs + 86
        for i, song in enumerate(songs, 1):
            draw.text((108, row_y + 4), str(i), fill=(*accent, 255), font=f_h2)
            title = _fit_text(draw, song.get("title") or "—", f_row, 620)
            artist = _fit_text(draw, song.get("artist") or "", f_row_sub, 620)
            cnt = f"{int(song.get('plays') or 0)}×"
            draw.text((160, row_y), title, fill=(244, 248, 244), font=f_row)
            draw.text((160, row_y + 36), artist, fill=(154, 166, 158), font=f_row_sub)
            cw = draw.textlength(cnt, font=f_h2)
            draw.text((W - 112 - cw, row_y + 12), cnt, fill=(224, 232, 226), font=f_h2)
            row_y += 88

    draw.text((76, 1278), "Generado localmente con Burdamix", fill=(120, 132, 124), font=f_label)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()
