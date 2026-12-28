difference() { cube([30, 30, 51]);
translate([15, 15, -1]) cylinder(d = 12, h = 53, $fn = 64);
translate([15, 0.59, 6]) rotate([90, 0, 0]) linear_extrude(1) text("50", size = 6, halign = "center", valign = "center", font = "Liberation Sans:style=Bold");
translate([-1, -1, 10.7]) cube([32, 1.6, 0.6]);
translate([15, 0.59, 16]) rotate([90, 0, 0]) linear_extrude(1) text("75", size = 6, halign = "center", valign = "center", font = "Liberation Sans:style=Bold");
translate([-1, -1, 20.7]) cube([32, 1.6, 0.6]);
translate([15, 0.59, 26]) rotate([90, 0, 0]) linear_extrude(1) text("100", size = 6, halign = "center", valign = "center", font = "Liberation Sans:style=Bold");
translate([-1, -1, 30.7]) cube([32, 1.6, 0.6]);
translate([15, 0.59, 36]) rotate([90, 0, 0]) linear_extrude(1) text("125", size = 6, halign = "center", valign = "center", font = "Liberation Sans:style=Bold");
translate([-1, -1, 40.7]) cube([32, 1.6, 0.6]);
translate([15, 0.59, 46]) rotate([90, 0, 0]) linear_extrude(1) text("150", size = 6, halign = "center", valign = "center", font = "Liberation Sans:style=Bold");
}