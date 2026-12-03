// =============================================================================
// Parametric 3D-Printable Enclosure for sEMG PCB Rev 2.0 (78 x 48 x 1.6 mm)
// Real-Time CoP-JointAngle-EMG System
//
// Set PART = "bottom", "top", or "both" to preview or export from OpenSCAD.
// Pre-generated binary STLs are included in this folder.
// =============================================================================

PART = "both"; // "bottom" | "top" | "both"

$fn = 48;

// PCB Rev 2.0 exact mechanical dimensions (mm)
pcb_w = 78.0;
pcb_h = 48.0;
pcb_t = 1.6;
wall  = 2.4;
clr   = 0.6;
ox    = wall + clr; // 3.0
oy    = wall + clr; // 3.0
box_w = pcb_w + 2 * ox; // 84.0
box_d = pcb_h + 2 * oy; // 54.0

floor_t  = 2.0;
bat_h    = 8.5; // Increase if using a thicker 1S LiPo cell
pcb_z    = floor_t + bat_h; // 10.5
bottom_h = 19.0;
lid_t    = 2.4;

// KiCad Y-down -> OpenSCAD Y-up mapping
function kx(x) = ox + x;
function ky(y) = oy + (pcb_h - y);

m3_holes = [
    [kx(4.0),  ky(4.0)],
    [kx(74.0), ky(4.0)],
    [kx(4.0),  ky(44.0)],
    [kx(74.0), ky(44.0)],
];

module bottom_shell() {
    difference() {
        union() {
            // Outer shell
            cube([box_w, box_d, bottom_h]);
            // Waist-belt / elastic-strap ears on back wall (zero supports)
            for (ex = [10.0, 50.0]) {
                translate([ex, box_d, 0])
                    difference() {
                        cube([24.0, 7.2, 3.2]);
                        translate([3.0, 1.8, -0.5]) cube([18.0, 3.2, 4.2]);
                    }
            }
        }
        // Main interior cavity
        translate([wall, wall, floor_t])
            cube([box_w - 2 * wall, box_d - 2 * wall, bottom_h]);
        // J1: 3.5 mm TRS Jack cutout on left wall (Y_kicad=22 -> Y_box=29)
        translate([-0.5, ky(22.0) - 5.0, pcb_z + 0.5])
            cube([wall + 1.0, 10.0, bottom_h]);
        // SW1: Power slide switch on front wall (X_kicad=24.5 -> X_box=27.5)
        translate([kx(24.5) - 5.2, -0.5, pcb_z + 0.8])
            cube([10.4, wall + 1.0, 4.8]);
        // J2: USB-C receptacle on front wall (X_kicad=42 -> X_box=45)
        translate([kx(42.0) - 6.2, -0.5, pcb_z + 0.5])
            cube([12.4, wall + 1.0, 6.7]);
        // 4x M3 bottom clearance holes
        for (p = m3_holes)
            translate([p[0], p[1], -0.5]) cylinder(d = 3.4, h = floor_t + 1.0);
    }
    // 4x M3 PCB standoffs
    for (p = m3_holes) {
        translate([p[0], p[1], floor_t])
            difference() {
                cylinder(d = 6.8, h = bat_h);
                translate([0, 0, -0.5]) cylinder(d = 3.4, h = bat_h + 1.0);
            }
    }
    // Battery bay retainer ribs
    translate([13.0, 12.0, floor_t]) cube([58.0, 1.6, 5.0]);
    translate([13.0, 40.4, floor_t]) cube([58.0, 1.6, 5.0]);
}

module top_lid() {
    // Printed upside-down (Z=0 is outer top face) -> zero supports
    boss_h = bottom_h - (pcb_z + pcb_t);
    difference() {
        union() {
            cube([box_w, box_d, lid_t]);
            // Alignment lip
            lip_in = wall + 0.25;
            lip_t  = 1.6;
            translate([lip_in + 6.0, lip_in, lid_t]) cube([box_w - 2*(lip_in + 6.0), lip_t, 2.8]);
            translate([box_w - lip_in - lip_t, lip_in + 6.0, lid_t]) cube([lip_t, box_d - 2*(lip_in + 6.0), 2.8]);
            // 4x M3 self-tapping bosses
            for (p = m3_holes) {
                translate([p[0], box_d - p[1], lid_t])
                    cylinder(d = 6.4, h = boss_h);
            }
        }
        // M3 pilot holes (2.7 mm for self-tapping M3x16 screws)
        for (p = m3_holes) {
            translate([p[0], box_d - p[1], lid_t - 0.1])
                cylinder(d = 2.7, h = boss_h + 1.0);
        }
        // D3 (Charge LED), D4 (Status LED), SW2 (RESET), SW3 (BOOT)
        for (pt = [[20.5, 36.8], [62.0, 36.5], [43.0, 6.5], [61.5, 43.0]]) {
            translate([kx(pt[0]), box_d - ky(pt[1]), -0.5])
                cylinder(d = 2.6, h = lid_t + 1.0);
        }
    }
}

if (PART == "bottom") {
    bottom_shell();
} else if (PART == "top") {
    top_lid();
} else {
    bottom_shell();
    translate([box_w + 10, 0, 0]) top_lid();
}
