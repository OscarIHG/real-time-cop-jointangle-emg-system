"""
Parametric 3D-Printable Enclosure Generator for sEMG PCB Rev 2.0 (78 x 48 mm)

Generates watertight, support-free binary STL files:
  - emg-enclosure-bottom.stl  (battery bay + 4x M3 standoffs + J1/J2/SW1 cutouts + strap ears)
  - emg-enclosure-top.stl     (snap-lip lid + 4x M3 bosses + D3/D4 LED & SW2/SW3 access holes)
And 3D preview images:
  - enclosure_preview.png

Coordinate system (box-local mm):
  - Outer box X in [0, 84.0], Y in [0, 54.0]
  - PCB (78.0 x 48.0 x 1.6 mm) sits at X in [3.0, 81.0], Y in [3.0, 51.0], Z in [10.5, 12.1]
    (KiCad Y-down mapped to CAD Y-up via y_box = 3.0 + (48.0 - y_kicad))
"""

from __future__ import annotations

import math
import struct
from pathlib import Path
from typing import List, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

OUT_DIR = Path(__file__).resolve().parent

# Shared mechanical dimensions (mm)
PCB_W = 78.0
PCB_H = 48.0
PCB_T = 1.6
WALL = 2.4
CLEARANCE = 0.6
PCB_OX = WALL + CLEARANCE  # 3.0 mm
PCB_OY = WALL + CLEARANCE  # 3.0 mm
BOX_W = PCB_W + 2 * PCB_OX  # 84.0 mm
BOX_D = PCB_H + 2 * PCB_OY  # 54.0 mm

FLOOR_T = 2.0
BAT_H = 8.5                 # Fits standard 1S LiPo 1000-1200 mAh (e.g. 603450 / 503562)
PCB_Z = FLOOR_T + BAT_H     # 10.5 mm (PCB bottom face)
BOTTOM_H = 19.0             # Split line height of bottom shell
LID_T = 2.4                 # Top plate thickness
TOTAL_H = BOTTOM_H + LID_T  # 21.4 mm (internal clearance above PCB = 9.3 mm)


def kicad_to_box(kx: float, ky: float) -> Tuple[float, float]:
    return PCB_OX + kx, PCB_OY + (PCB_H - ky)


# Exact PCB Rev 2.0 feature centers in box coordinates
HOLES_M3 = [kicad_to_box(x, y) for x, y in ((4.0, 4.0), (74.0, 4.0), (4.0, 44.0), (74.0, 44.0))]
J1_XY = kicad_to_box(0.0, 22.0)      # 3.5 mm TRS Jack on left wall (Y_box = 29.0)
J2_XY = kicad_to_box(42.0, 48.0)     # USB-C on front wall (X_box = 45.0)
SW1_XY = kicad_to_box(24.5, 48.0)    # Power slide switch on front wall (X_box = 27.5)
D3_XY = kicad_to_box(20.5, 36.8)     # Charge LED (Red)
D4_XY = kicad_to_box(62.0, 36.5)     # Status LED (White)
SW2_XY = kicad_to_box(43.0, 6.5)     # RESET tactile button
SW3_XY = kicad_to_box(61.5, 43.0)    # BOOT tactile button


Tri = Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]


def add_box(tris: List[Tri], x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> None:
    """Append an outward-oriented watertight axis-aligned box (12 triangles)."""
    if x1 <= x0 + 1e-6 or y1 <= y0 + 1e-6 or z1 <= z0 + 1e-6:
        return
    p = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    faces = [
        (0, 3, 2), (0, 2, 1),  # bottom (-Z)
        (4, 5, 6), (4, 6, 7),  # top (+Z)
        (0, 1, 5), (0, 5, 4),  # front (-Y)
        (2, 3, 7), (2, 7, 6),  # back (+Y)
        (0, 4, 7), (0, 7, 3),  # left (-X)
        (1, 2, 6), (1, 6, 5),  # right (+X)
    ]
    for a, b, c in faces:
        tris.append((p[a], p[b], p[c]))


def add_hollow_cylinder(
    tris: List[Tri], cx: float, cy: float, r_in: float, r_out: float, z0: float, z1: float, segs: int = 28
) -> None:
    """Append an outward-oriented watertight hollow cylinder (boss/standoff)."""
    ang = [2.0 * math.pi * i / segs for i in range(segs)]
    cos_a = [math.cos(a) for a in ang]
    sin_a = [math.sin(a) for a in ang]
    for i in range(segs):
        j = (i + 1) % segs
        xo0, yo0 = cx + r_out * cos_a[i], cy + r_out * sin_a[i]
        xo1, yo1 = cx + r_out * cos_a[j], cy + r_out * sin_a[j]
        xi0, yi0 = cx + r_in * cos_a[i], cy + r_in * sin_a[i]
        xi1, yi1 = cx + r_in * cos_a[j], cy + r_in * sin_a[j]
        # Outer wall
        tris.append(((xo0, yo0, z0), (xo1, yo1, z0), (xo1, yo1, z1)))
        tris.append(((xo0, yo0, z0), (xo1, yo1, z1), (xo0, yo0, z1)))
        # Inner wall (reversed normal pointing inward)
        tris.append(((xi0, yi0, z0), (xi1, yi1, z1), (xi1, yi1, z0)))
        tris.append(((xi0, yi0, z0), (xi0, yi0, z1), (xi1, yi1, z1)))
        # Top ring (+Z)
        tris.append(((xi0, yi0, z1), (xo0, yo0, z1), (xo1, yo1, z1)))
        tris.append(((xi0, yi0, z1), (xo1, yo1, z1), (xi1, yi1, z1)))
        # Bottom ring (-Z)
        tris.append(((xi0, yi0, z0), (xo1, yo1, z0), (xo0, yo0, z0)))
        tris.append(((xi0, yi0, z0), (xi1, yi1, z0), (xo1, yo1, z0)))


def add_plate_with_rect_holes(
    tris: List[Tri],
    x0: float, x1: float, y0: float, y1: float, z0: float, z1: float,
    holes: List[Tuple[float, float, float, float]],
) -> None:
    """Exact partition of a rectangular slab [x0,x1]x[y0,y1]x[z0,z1] minus rectangular openings."""
    xs = sorted({x0, x1} | {v for h in holes for v in (max(x0, h[0]), min(x1, h[1]))})
    ys = sorted({y0, y1} | {v for h in holes for v in (max(y0, h[2]), min(y1, h[3]))})
    for i in range(len(xs) - 1):
        xa, xb = xs[i], xs[i + 1]
        if xb - xa < 1e-6:
            continue
        xm = 0.5 * (xa + xb)
        for j in range(len(ys) - 1):
            ya, yb = ys[j], ys[j + 1]
            if yb - ya < 1e-6:
                continue
            ym = 0.5 * (ya + yb)
            if any(h[0] < xm < h[1] and h[2] < ym < h[3] for h in holes):
                continue
            add_box(tris, xa, xb, ya, yb, z0, z1)


def add_wall_x_with_cutouts(
    tris: List[Tri], x0: float, x1: float, y0: float, y1: float, z0: float, z1: float,
    cutouts: List[Tuple[float, float, float, float]],  # (ya, yb, za, zb)
) -> None:
    ys = sorted({y0, y1} | {v for c in cutouts for v in (max(y0, c[0]), min(y1, c[1]))})
    zs = sorted({z0, z1} | {v for c in cutouts for v in (max(z0, c[2]), min(z1, c[3]))})
    for i in range(len(ys) - 1):
        ya, yb = ys[i], ys[i + 1]
        ym = 0.5 * (ya + yb)
        for j in range(len(zs) - 1):
            za, zb = zs[j], zs[j + 1]
            zm = 0.5 * (za + zb)
            if any(c[0] < ym < c[1] and c[2] < zm < c[3] for c in cutouts):
                continue
            add_box(tris, x0, x1, ya, yb, za, zb)


def add_wall_y_with_cutouts(
    tris: List[Tri], x0: float, x1: float, y0: float, y1: float, z0: float, z1: float,
    cutouts: List[Tuple[float, float, float, float]],  # (xa, xb, za, zb)
) -> None:
    xs = sorted({x0, x1} | {v for c in cutouts for v in (max(x0, c[0]), min(x1, c[1]))})
    zs = sorted({z0, z1} | {v for c in cutouts for v in (max(z0, c[2]), min(z1, c[3]))})
    for i in range(len(xs) - 1):
        xa, xb = xs[i], xs[i + 1]
        xm = 0.5 * (xa + xb)
        for j in range(len(zs) - 1):
            za, zb = zs[j], zs[j + 1]
            zm = 0.5 * (za + zb)
            if any(c[0] < xm < c[1] and c[2] < zm < c[3] for c in cutouts):
                continue
            add_box(tris, xa, xb, y0, y1, za, zb)


def build_bottom_shell() -> List[Tri]:
    tris: List[Tri] = []
    # 1. Floor (Z = 0..2.0) with 4x M3 clearance holes (3.4 mm square-equivalent or circular via bosses)
    # Use 3.4 mm square clearance pockets in floor so M3 screws enter standoffs cleanly without supports
    m3_floor_holes = [(cx - 1.7, cx + 1.7, cy - 1.7, cy + 1.7) for cx, cy in HOLES_M3]
    add_plate_with_rect_holes(tris, 0.0, BOX_W, 0.0, BOX_D, 0.0, FLOOR_T, m3_floor_holes)

    # 2. Four perimeter walls (Z = FLOOR_T..BOTTOM_H)
    # Left wall (X = 0..WALL): 3.5 mm TRS Jack J1 cutout centered at Y=29.0 (open at top split line)
    j1_y = J1_XY[1]
    add_wall_x_with_cutouts(
        tris, 0.0, WALL, 0.0, BOX_D, FLOOR_T, BOTTOM_H,
        cutouts=[(j1_y - 5.0, j1_y + 5.0, PCB_Z + 0.5, BOTTOM_H)],
    )
    # Right wall (X = BOX_W - WALL..BOX_W): solid plastic (BLE antenna zone, zero metal)
    add_box(tris, BOX_W - WALL, BOX_W, 0.0, BOX_D, FLOOR_T, BOTTOM_H)
    # Back wall (Y = BOX_D - WALL..BOX_D): solid
    add_box(tris, WALL, BOX_W - WALL, BOX_D - WALL, BOX_D, FLOOR_T, BOTTOM_H)
    # Front wall (Y = 0..WALL): SW1 slide switch (X=27.5) + J2 USB-C (X=45.0)
    sw1_x, j2_x = SW1_XY[0], J2_XY[0]
    add_wall_y_with_cutouts(
        tris, WALL, BOX_W - WALL, 0.0, WALL, FLOOR_T, BOTTOM_H,
        cutouts=[
            (sw1_x - 5.2, sw1_x + 5.2, PCB_Z + 0.8, PCB_Z + 5.6),
            (j2_x - 6.2, j2_x + 6.2, PCB_Z + 0.5, PCB_Z + 7.2),
        ],
    )

    # 3. Four corner M3 standoffs supporting PCB at Z = 10.5 mm (OD 6.8 mm, ID 3.4 mm)
    for cx, cy in HOLES_M3:
        add_hollow_cylinder(tris, cx, cy, r_in=1.7, r_out=3.4, z0=FLOOR_T, z1=PCB_Z)

    # 4. Internal battery-bay retention ribs (keeps 1S LiPo centered, below PCB solder joints)
    add_box(tris, 13.0, 71.0, 12.0, 13.6, FLOOR_T, FLOOR_T + 5.0)
    add_box(tris, 13.0, 71.0, 40.4, 42.0, FLOOR_T, FLOOR_T + 5.0)

    # 5. Two flat waist-belt / elastic-strap ears on the unobstructed back wall (Y = BOX_D..BOX_D + 7.0)
    # Prints flat on build plate with ZERO supports; accepts 25-30 mm elastic band
    ear_h = 3.2
    for ex0, ex1 in ((10.0, 34.0), (50.0, 74.0)):
        add_plate_with_rect_holes(
            tris, ex0, ex1, BOX_D, BOX_D + 7.2, 0.0, ear_h,
            holes=[(ex0 + 3.0, ex1 - 3.0, BOX_D + 1.8, BOX_D + 5.0)],
        )

    return tris


def build_top_lid() -> List[Tri]:
    """Built upside-down (Z=0 is outer top face) so it prints flat with ZERO supports."""
    tris: List[Tri] = []
    # 1. Top plate (Z = 0..LID_T) with 2x LED viewing holes (D3, D4) & 2x button pinholes (SW2, SW3)
    # Mirror X? No, keep same X, Y and flip Z at assembly; when printed top-down, mirror Y around BOX_D/2.
    def flip_y(xy: Tuple[float, float]) -> Tuple[float, float]:
        return xy[0], BOX_D - xy[1]

    holes_top = []
    for xy, half in ((D3_XY, 1.3), (D4_XY, 1.3), (SW2_XY, 1.3), (SW3_XY, 1.3)):
        hx, hy = flip_y(xy)
        holes_top.append((hx - half, hx + half, hy - half, hy + half))
    add_plate_with_rect_holes(tris, 0.0, BOX_W, 0.0, BOX_D, 0.0, LID_T, holes_top)

    # 2. Inner snap-alignment lip (inset by WALL + 0.25 = 2.65 mm, thickness 1.6 mm, height 2.8 mm)
    lip_in = WALL + 0.25
    lip_t = 1.6
    lip_h = LID_T + 2.8
    # Back lip (corresponds to Y=BOX_D in assembled box -> Y=0 in flipped lid; wait: flip_y maps Y=0 -> BOX_D)
    # Front wall (USB-C & SW1 at Y_assembled=0 -> Y_flipped=BOX_D): leave clear around SW1 & J2
    add_box(tris, lip_in + 6.0, BOX_W - lip_in - 6.0, lip_in, lip_in + lip_t, LID_T, lip_h)  # back wall
    add_box(tris, lip_in + 6.0, SW1_XY[0] - 6.5, BOX_D - lip_in - lip_t, BOX_D - lip_in, LID_T, lip_h)
    add_box(tris, J2_XY[0] + 7.5, BOX_W - lip_in - 6.0, BOX_D - lip_in - lip_t, BOX_D - lip_in, LID_T, lip_h)
    # Right lip (antenna wall, solid)
    add_box(tris, BOX_W - lip_in - lip_t, BOX_W - lip_in, lip_in + 6.0, BOX_D - lip_in - 6.0, LID_T, lip_h)
    # Left lip (clear around J1 at Y_flipped = BOX_D - 29.0 = 25.0)
    j1_yf = BOX_D - J1_XY[1]
    add_box(tris, lip_in, lip_in + lip_t, lip_in + 6.0, j1_yf - 6.0, LID_T, lip_h)
    add_box(tris, lip_in, lip_in + lip_t, j1_yf + 6.0, BOX_D - lip_in - 6.0, LID_T, lip_h)

    # 3. Four corner M3 self-tapping screw bosses reaching down to clamp PCB top face
    # Assembled distance from lid inner face to PCB top = BOTTOM_H - (PCB_Z + PCB_T) = 19.0 - 12.1 = 6.9 mm
    boss_h = LID_T + (BOTTOM_H - (PCB_Z + PCB_T))
    for cx, cy in HOLES_M3:
        fx, fy = flip_y((cx, cy))
        add_hollow_cylinder(tris, fx, fy, r_in=1.35, r_out=3.2, z0=LID_T, z1=boss_h)

    return tris


def write_binary_stl(path: Path, tris: List[Tri], header_text: str) -> None:
    hdr = header_text.encode("ascii", errors="replace")[:80].ljust(80, b"\x00")
    with path.open("wb") as f:
        f.write(hdr)
        f.write(struct.pack("<I", len(tris)))
        for a, b, c in tris:
            ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            norm = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            f.write(struct.pack(
                "<12fH",
                nx / norm, ny / norm, nz / norm,
                a[0], a[1], a[2],
                b[0], b[1], b[2],
                c[0], c[1], c[2],
                0,
            ))


def render_preview(bottom_tris: List[Tri], top_tris: List[Tri], png_path: Path) -> None:
    fig = plt.figure(figsize=(11, 5.2), dpi=160)
    for idx, (title, tris, color) in enumerate((
        ("Bottom Shell (emg-enclosure-bottom.stl)", bottom_tris, "#2E7D32"),
        ("Top Lid — print orientation (emg-enclosure-top.stl)", top_tris, "#1565C0"),
    ), start=1):
        ax = fig.add_subplot(1, 2, idx, projection="3d")
        poly = Poly3DCollection(tris, facecolor=color, edgecolor="#1B1B1B", linewidths=0.15, alpha=0.88)
        ax.add_collection3d(poly)
        ax.set_xlim(-2, BOX_W + 4)
        ax.set_ylim(-2, BOX_D + 10)
        ax.set_zlim(0, 26)
        ax.set_box_aspect((BOX_W + 6, BOX_D + 12, 26))
        ax.view_init(elev=26, azim=-58)
        ax.set_xlabel("X [mm]")
        ax.set_ylabel("Y [mm]")
        ax.set_zlabel("Z [mm]")
        ax.set_title(title, fontsize=10)
    fig.suptitle("sEMG PCB Rev 2.0 — 3D Printable Enclosure (84 x 54 x 21.4 mm, Support-Free)", fontsize=11)
    fig.tight_layout()
    fig.savefig(png_path, dpi=160)
    plt.close(fig)


def main() -> None:
    bottom = build_bottom_shell()
    top = build_top_lid()
    b_path = OUT_DIR / "emg-enclosure-bottom.stl"
    t_path = OUT_DIR / "emg-enclosure-top.stl"
    write_binary_stl(b_path, bottom, "sEMG PCB Rev 2.0 Enclosure Bottom (84x54x19mm)")
    write_binary_stl(t_path, top, "sEMG PCB Rev 2.0 Enclosure Top Lid (84x54mm)")
    render_preview(bottom, top, OUT_DIR / "enclosure_preview.png")
    print(f"Generated {b_path.name} ({len(bottom)} tris, {b_path.stat().st_size} B)")
    print(f"Generated {t_path.name} ({len(top)} tris, {t_path.stat().st_size} B)")
    print("Generated enclosure_preview.png")


if __name__ == "__main__":
    main()
