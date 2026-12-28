# Contributing

Thanks for wanting to help! Taller 3D started as a tool for one printer (Elegoo Centauri Carbon 2), and
the goal is to make it useful for other printers too. Issues, ideas and pull requests are welcome, in
English or Spanish.

## Adding another printer

Most of the app (quotes, inventory, history, slicing with OrcaSlicer, G-code analysis, mesh tools) is
printer-agnostic. These are the printer-specific pieces:

| What | Where | CC2 today |
|---|---|---|
| Connection, status, camera, upload, start/pause/stop | `taller3d/app.py`, `imprimir.py`, `seguridad.py`, `consumo.py`, `timelapse.py` | [pycentauri](https://github.com/brandonrthomas/pycentauri) (MQTT 1883, HTTP 80, MJPEG 8080) |
| Slicer profiles (machine, process, filament) | `taller3d/config.py`, `slicer.aplanar()` | ElegooSlicer's CC2 JSON profiles |
| Multicolor purge volumes | `taller3d/purga.py`, `slicer.analizar_gcode()` | firmware `M6211 … L<mm>` command |
| Bed size and exclusion zones | machine profile, plus the size check in `taller3d/slicer.py` | 256 × 256 × 256 mm, front-right corner excluded |
| Printer-screen thumbnail format | `taller3d/miniatura.py` | ElegooSlicer's `THUMBNAIL_BLOCK` |

A good first step is a small "printer driver" interface (connect, status, camera frame, upload, start,
pause, resume, stop, file list, history) with the CC2 as the first implementation. Moonraker/Klipper,
OctoPrint, Bambu LAN mode or PrusaLink would be natural next drivers. If you want to work on this, open an
issue first so we can agree on the shape.

## Reporting a bug

Include your OS, Python version, printer model and firmware, and the relevant part of `data/taller3d.log`.
Never paste your `config.json`: it contains the printer access code.

## Pull requests

- Keep changes focused; one feature or fix per PR.
- Run the app (`python -m taller3d`) and try what you changed. If you touch slicing, include the
  time/grams before and after for a sample model.
- The code and UI are in Spanish for now. New code can be in either language; consistency within a file
  matters more.
- Don't commit third-party models (Printables, MakerWorld, manufacturer files) unless their license
  allows redistribution.
