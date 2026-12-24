"""
Open-Map Geopolitical Reference Generator for Sundiall Editorial.

Fetches simplified open-source geopolitical boundaries (Natural Earth GeoJSON,
IBGE Brazil Macro-Regions GeoJSON, and OpenStreetMap Nominatim geocoding) and
renders a clean, textless 9:16 Constructivist + Precisionist + Bauhaus
tactile paper-cutout map PNG with zero border deformation.
"""

import json
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import httpx
from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
MAPS_CACHE_DIR = ROOT_DIR / "shared" / "assets" / "maps"

NATURAL_EARTH_COUNTRIES_URL = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson"
)
# IBGE Regiao Nordeste (codigo 2) simplified GeoJSON
IBGE_NORDESTE_URL = (
    "https://servicodados.ibge.gov.br/api/v3/malhas/regioes/2?formato=application/vnd.geo+json&qualidade=minima"
)
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

# Known fast coordinates to avoid unnecessary network calls for common hubs
KNOWN_COORDS: Dict[str, Tuple[float, float]] = {
    "fortaleza": (-3.7319, -38.5267),
    "nordeste": (-8.0, -39.5),
    "northeast brazil": (-8.0, -39.5),
    "brasil": (-14.235, -51.9253),
    "brazil": (-14.235, -51.9253),
    "estados unidos": (37.0902, -95.7129),
    "united states": (37.0902, -95.7129),
    "us": (37.0902, -95.7129),
    "miami": (25.7617, -80.1918),
    "europa": (48.8566, 2.3522),
    "europe": (48.8566, 2.3522),
    "lisboa": (38.7223, -9.1393),
    "africa": (6.5244, 3.3792),
    "áfrica": (6.5244, 3.3792),
}


async def _fetch_cached_json(url: str, cache_name: str, timeout: float = 20.0) -> Optional[dict]:
    MAPS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = MAPS_CACHE_DIR / cache_name
    if cache_path.exists():
        try:
            return json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        resp = await client.get(url, headers={"User-Agent": "SundiallEditorial/1.0"})
        if resp.status_code == 200:
            data = resp.json()
            cache_path.write_text(json.dumps(data), encoding="utf-8")
            return data
    return None


async def geocode_place(query: str) -> Optional[Tuple[float, float]]:
    key = query.strip().lower()
    if key in KNOWN_COORDS:
        return KNOWN_COORDS[key]

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            NOMINATIM_URL,
            params={"q": query, "format": "json", "limit": 1},
            headers={"User-Agent": "SundiallEditorial/1.0"},
        )
        if resp.status_code == 200:
            items = resp.json()
            if items:
                return float(items[0]["lat"]), float(items[0]["lon"])
    return None


def _project(lat: float, lon: float, bbox: Tuple[float, float, float, float], w: int, h: int) -> Tuple[float, float]:
    """Equirectangular projection mapped to pixel coordinates (lon_min, lat_min, lon_max, lat_max)."""
    lon_min, lat_min, lon_max, lat_max = bbox
    x = (lon - lon_min) / (lon_max - lon_min) * w
    y = (1.0 - (lat - lat_min) / (lat_max - lat_min)) * h
    return x, y


def _draw_geojson_geom(
    draw: ImageDraw.ImageDraw,
    geom: dict,
    bbox: Tuple[float, float, float, float],
    w: int,
    h: int,
    fill: Tuple[int, int, int, int],
    outline: Tuple[int, int, int, int],
    width: int = 2,
):
    gtype = geom.get("type")
    coords = geom.get("coordinates", [])
    polys = [coords] if gtype == "Polygon" else (coords if gtype == "MultiPolygon" else [])
    for poly in polys:
        if not poly:
            continue
        exterior = poly[0]
        pts = [_project(lat, lon, bbox, w, h) for lon, lat in exterior]
        if len(pts) >= 3:
            draw.polygon(pts, fill=fill)
            if width > 0:
                draw.line(pts + [pts[0]], fill=outline, width=width, joint="curve")


def _composite_with_paper_shadow(
    base: Image.Image,
    layer: Image.Image,
    offset: Tuple[int, int] = (7, 10),
    blur_radius: int = 8,
    shadow_alpha: int = 145,
) -> Image.Image:
    """Composites an RGBA paper-cutout layer onto base with a realistic diffused cast drop shadow."""
    alpha = layer.split()[3]
    shadow_mask = alpha.point(lambda p: int(p * (shadow_alpha / 255.0)))
    shadow_img = Image.new("RGBA", base.size, (5, 10, 18, 0))
    shadow_fill = Image.new("RGBA", base.size, (5, 10, 18, 255))
    shadow_img.paste(shadow_fill, (0, 0), shadow_mask)
    shadow_img = ImageChops.offset(shadow_img, offset[0], offset[1]).filter(
        ImageFilter.GaussianBlur(radius=blur_radius)
    )
    out = Image.alpha_composite(base, shadow_img)
    return Image.alpha_composite(out, layer)


def _draw_curved_arc(
    draw: ImageDraw.ImageDraw,
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    arc_offset: float = -45.0,
    scale: float = 1.0,
):
    x1, y1 = p1
    x2, y2 = p2
    mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / length, dx / length
    cx, cy = mx + nx * arc_offset * scale, my + ny * arc_offset * scale

    pts = []
    steps = 44
    for i in range(steps + 1):
        t = i / steps
        bx = (1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t ** 2 * x2
        by = (1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t ** 2 * y2
        pts.append((bx, by))

    # Outer cyan glow + crisp Precisionist fiber core
    draw.line(pts, fill=(0, 180, 216, 90), width=max(4, int(9 * scale)))
    draw.line(pts, fill=(0, 180, 216, 255), width=max(2, int(4 * scale)))
    draw.line(pts, fill=(180, 244, 255, 255), width=max(1, int(2 * scale)))


def _apply_tactile_paper_grain(img: Image.Image, strength: int = 12) -> Image.Image:
    """Adds subtle archival uncoated paper fiber grain without altering map geometry."""
    w, h = img.size
    noise = Image.effect_noise((w, h), strength).convert("L")
    # Center noise around 128 and blend softly
    r, g, b, a = img.split()
    noise_rgb = Image.merge("RGB", (noise, noise, noise))
    base_rgb = Image.merge("RGB", (r, g, b))
    blended = ImageChops.add(
        ImageChops.multiply(base_rgb, Image.new("RGB", (w, h), (242, 242, 242))),
        ImageChops.multiply(noise_rgb, Image.new("RGB", (w, h), (22, 22, 22))),
    )
    br, bg, bb = blended.split()
    return Image.merge("RGBA", (br, bg, bb, a))


def _project_ortho(
    lon: float,
    lat: float,
    center_lon: float,
    center_lat: float,
    tilt_deg: float,
    cx: float,
    cy: float,
    radius: float,
) -> Tuple[float, float, float]:
    """Orthographic globe projection returning (px, py, cos_c visibility)."""
    lam = math.radians(lon)
    phi = math.radians(lat)
    lam0 = math.radians(center_lon)
    phi0 = math.radians(center_lat)
    d_lam = lam - lam0
    cos_c = math.sin(phi0) * math.sin(phi) + math.cos(phi0) * math.cos(phi) * math.cos(d_lam)
    x = math.cos(phi) * math.sin(d_lam)
    y = math.cos(phi0) * math.sin(phi) - math.sin(phi0) * math.cos(phi) * math.cos(d_lam)
    if tilt_deg:
        th = math.radians(tilt_deg)
        xr = x * math.cos(th) - y * math.sin(th)
        yr = x * math.sin(th) + y * math.cos(th)
        x, y = xr, yr
    return cx + x * radius, cy - y * radius, cos_c


def _draw_geojson_globe(
    draw: ImageDraw.ImageDraw,
    geom: Dict,
    center_lon: float,
    center_lat: float,
    tilt_deg: float,
    cx: float,
    cy: float,
    radius: float,
    fill: Tuple[int, int, int, int],
    outline: Tuple[int, int, int, int],
    line_width: int = 2,
):
    gtype = geom.get("type")
    coords = geom.get("coordinates", [])
    polys = [coords] if gtype == "Polygon" else (coords if gtype == "MultiPolygon" else [])
    for poly in polys:
        if not poly:
            continue
        ring = poly[0]
        pts = []
        vis = 0
        for lon, lat in ring:
            px, py, cos_c = _project_ortho(lon, lat, center_lon, center_lat, tilt_deg, cx, cy, radius)
            if cos_c >= 0:
                vis += 1
            else:
                dx, dy = px - cx, py - cy
                norm = math.hypot(dx, dy) or 1.0
                px, py = cx + (dx / norm) * radius, cy + (dy / norm) * radius
            pts.append((px, py))
        if vis >= 2 and len(pts) >= 3:
            draw.polygon(pts, fill=fill, outline=outline, width=line_width)


async def generate_geopolitical_reference_map(
    output_path: Path,
    bbox: Tuple[float, float, float, float] = (-105.0, -35.0, 25.0, 58.0),
    highlight_brazil_nordeste: bool = False,
    hub_point: Optional[Tuple[float, float]] = None,
    connections: Optional[List[Tuple[float, float]]] = None,
    width: int = 576,
    height: int = 1024,
    mode: str = "map",
    tilt_deg: float = 0.0,
    center_lon: float = -45.0,
    center_lat: float = 15.0,
) -> Path:
    """
    Generates a simplified 9:16 Constructivist + Precisionist + Bauhaus
    paper-cutout geopolitical map PNG from open Natural Earth + IBGE data.
    """
    scale = width / 576.0
    countries = await _fetch_cached_json(NATURAL_EARTH_COUNTRIES_URL, "ne_110m_countries.geojson")
    nordeste = await _fetch_cached_json(IBGE_NORDESTE_URL, "ibge_nordeste.geojson") if highlight_brazil_nordeste else None

    # 1. Prussian Blueprint Paper Base + Precisionist Grid + Constructivist Diagonal Axes
    canvas = Image.new("RGBA", (width, height), (15, 41, 66, 255))
    bg_draw = ImageDraw.Draw(canvas)

    grid_step = int(96 * scale)
    for gx in range(0, width, grid_step):
        bg_draw.line([(gx, 0), (gx, height)], fill=(23, 56, 88, 255), width=max(1, int(scale)))
    for gy in range(0, height, grid_step):
        bg_draw.line([(0, gy), (width, gy)], fill=(23, 56, 88, 255), width=max(1, int(scale)))

    # Constructivist 45-degree structural drafting axes anchored on Fortaleza hub (or center)
    anchor_x, anchor_y = (
        _project(hub_point[0], hub_point[1], bbox, width, height)
        if hub_point
        else (width * 0.5, height * 0.65)
    )
    diag = max(width, height) * 1.5
    bg_draw.line(
        [(anchor_x - diag, anchor_y + diag), (anchor_x + diag, anchor_y - diag)],
        fill=(230, 57, 70, 90),
        width=max(2, int(2 * scale)),
    )
    bg_draw.line(
        [(anchor_x - diag, anchor_y - diag), (anchor_x + diag, anchor_y + diag)],
        fill=(255, 183, 3, 75),
        width=max(1, int(1.5 * scale)),
    )

    # 2. Continents Paper-Cutout Layer (map or orthographic globe)
    continents_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    c_draw = ImageDraw.Draw(continents_layer)
    brazil_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    b_draw = ImageDraw.Draw(brazil_layer)

    if mode == "globe":
        cx, cy = width * 0.5, height * 0.46
        radius = width * 0.38
        ocean_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        o_bg = ImageDraw.Draw(ocean_layer)
        o_bg.ellipse(
            [cx - radius, cy - radius, cx + radius, cy + radius],
            fill=(24, 62, 82, 255),
            outline=(244, 241, 234, 180),
            width=max(2, int(2.5 * scale)),
        )
        canvas = _composite_with_paper_shadow(
            canvas, ocean_layer, offset=(int(6 * scale), int(10 * scale)), blur_radius=max(4, int(8 * scale)), shadow_alpha=155
        )
        if countries:
            for feat in countries.get("features", []):
                _draw_geojson_globe(
                    c_draw,
                    feat.get("geometry", {}),
                    center_lon=center_lon,
                    center_lat=center_lat,
                    tilt_deg=tilt_deg,
                    cx=cx,
                    cy=cy,
                    radius=radius,
                    fill=(232, 224, 205, 255),
                    outline=(26, 26, 26, 180),
                    line_width=max(1, int(1.5 * scale)),
                )
        if abs(tilt_deg) > 0.5:
            th = math.radians(tilt_deg)
            ax_len = radius * 1.28
            dx, dy = math.sin(th) * ax_len, math.cos(th) * ax_len
            c_draw.line([(cx - dx, cy + dy), (cx + dx, cy - dy)], fill=(230, 57, 70, 210), width=max(2, int(2.5 * scale)))
    elif countries:
        for feat in countries.get("features", []):
            iso = feat.get("properties", {}).get("ISO_A3", "")
            if iso == "BRA":
                _draw_geojson_geom(
                    b_draw,
                    feat.get("geometry", {}),
                    bbox,
                    width,
                    height,
                    fill=(53, 72, 92, 255),
                    outline=(110, 138, 165, 255),
                    width=max(2, int(2 * scale)),
                )
            else:
                _draw_geojson_geom(
                    c_draw,
                    feat.get("geometry", {}),
                    bbox,
                    width,
                    height,
                    fill=(34, 44, 56, 255),
                    outline=(68, 86, 104, 255),
                    width=max(1, int(1.5 * scale)),
                )

    canvas = _composite_with_paper_shadow(
        canvas, continents_layer, offset=(int(5 * scale), int(8 * scale)), blur_radius=max(3, int(6 * scale)), shadow_alpha=125
    )
    canvas = _composite_with_paper_shadow(
        canvas, brazil_layer, offset=(int(6 * scale), int(9 * scale)), blur_radius=max(4, int(7 * scale)), shadow_alpha=145
    )

    # 3. Highlighted Region Paper Cutout (Nordeste do Brasil in Constructivist Vermilion + Amber edge)
    if nordeste:
        nordeste_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        n_draw = ImageDraw.Draw(nordeste_layer)
        for feat in nordeste.get("features", []):
            _draw_geojson_geom(
                n_draw,
                feat.get("geometry", {}),
                bbox,
                width,
                height,
                fill=(230, 57, 70, 255),
                outline=(255, 183, 3, 255),
                width=max(2, int(3 * scale)),
            )
        canvas = _composite_with_paper_shadow(
            canvas, nordeste_layer, offset=(int(7 * scale), int(11 * scale)), blur_radius=max(4, int(8 * scale)), shadow_alpha=175
        )

    # 4. Bauhaus Geometric Framing & Submarine Fiber Arcs
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    o_draw = ImageDraw.Draw(overlay)

    # Subtle Bauhaus geometric corner brackets (purely visual)
    m = int(24 * scale)
    b_len = int(42 * scale)
    bw = max(2, int(3 * scale))
    o_draw.line([(m, m + b_len), (m, m), (m + b_len, m)], fill=(244, 241, 234, 150), width=bw)
    o_draw.line([(width - m - b_len, m), (width - m, m), (width - m, m + b_len)], fill=(244, 241, 234, 150), width=bw)

    if hub_point and connections:
        hp = _project(hub_point[0], hub_point[1], bbox, width, height)
        for idx, target in enumerate(connections):
            tp = _project(target[0], target[1], bbox, width, height)
            offset = -42.0 if idx % 2 == 0 else 42.0
            _draw_curved_arc(o_draw, hp, tp, arc_offset=offset, scale=scale)
            tx, ty = tp
            r_outer = 12 * scale
            r_inner = 7 * scale
            o_draw.ellipse([tx - r_outer, ty - r_outer, tx + r_outer, ty + r_outer], outline=(244, 241, 234, 220), width=max(1, int(2 * scale)))
            o_draw.ellipse([tx - r_inner, ty - r_inner, tx + r_inner, ty + r_inner], fill=(255, 183, 3, 255))

    if hub_point:
        hx, hy = _project(hub_point[0], hub_point[1], bbox, width, height)
        for r_mul, col in [(26, (0, 180, 216, 150)), (17, (244, 241, 234, 230))]:
            rr = r_mul * scale
            o_draw.ellipse([hx - rr, hy - rr, hx + rr, hy + rr], outline=col, width=max(2, int(2.5 * scale)))
        rc = 9 * scale
        o_draw.ellipse([hx - rc, hy - rc, hx + rc, hy + rc], fill=(255, 183, 3, 255), outline=(26, 26, 26, 255), width=max(1, int(2 * scale)))

    canvas = Image.alpha_composite(canvas, overlay)
    canvas = _apply_tactile_paper_grain(canvas, strength=14)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(output_path, "PNG")
    return output_path
