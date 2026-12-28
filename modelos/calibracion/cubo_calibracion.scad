// Cubo de calibración 20 mm con letras X/Y/Z en relieve hundido
$fn = 32;
difference() {
  cube(20);
  translate([10, 0.6, 10]) rotate([90, 0, 0]) linear_extrude(1) text("X", 9, halign="center", valign="center");
  translate([19.4, 10, 10]) rotate([90, 0, 90]) linear_extrude(1) text("Y", 9, halign="center", valign="center");
  translate([10, 10, 19.4]) linear_extrude(1) text("Z", 9, halign="center", valign="center");
}
