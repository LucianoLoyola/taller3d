# Taller 3D

**A self-hosted control panel for the Elegoo Centauri Carbon 2**: live camera, printer control,
filament inventory, real-cost quotes (material + purge + time + energy) and one-click printing.
It runs on your own machine and talks to the printer over the local network — no Elegoo cloud.

*[Leer en español](README.es.md)*

> Tested with the **Centauri Carbon 2** (firmware 02.01.01.13) and its 4-spool **Canvas**.
> Other printers are not supported yet — [help us add yours](CONTRIBUTING.md).

## Features

| Section | What it does |
|---|---|
| **Printer** | Live video, status, progress, layer, time left, temperatures, pause/resume/stop, light, Canvas tray status and the printer's own job history. |
| **Quote & print** | Drop an STL / 3MF / OBJ / STEP / SCAD (sliced with OrcaSlicer and the official CC2 profiles) or an already sliced G-code. Shows time, grams of model and purge per filament, and a full cost breakdown with a suggested price. "Send to print" uploads the file and starts it. |
| **Inventory** | Spools with brand, material, color, remaining weight, price per kg, density, slicer profile and Canvas tray. Consumption is deducted automatically when a print finishes — even if it was started from the printer's screen. |
| **History** | Every quote and job, ready to reopen and recalculate. Optional per-layer timelapse from the printer camera. |
| **Settings** | kWh price, power draw, printer amortization, maintenance, labor, failure margin, profit, extras and rounding. |

Also included:

- **Multicolor done right.** The CC2 purges with the firmware command `M6211 … L<mm>`, which the
  slicer's statistics don't count. Taller 3D reads it from the G-code, computes it with ElegooSlicer's
  flush formula plus Elegoo's CC2 rules, and has an *eco* mode that cuts purge by ~50 %.
- **Thumbnails.** The OrcaSlicer CLI can't render the preview the printer screen shows; Taller 3D draws
  one from the toolpaths (isometric, real colors).
- **Safety watchdog.** If a print starts with no filament reaching the toolhead, it stops it.
- **Command line tools**: `imprimir.py` (slice / print), `editar.py` (scale, cut, drill, boolean, split
  3MF, repair) and `calibrar.py` (temperature, pressure advance, retraction, flow and speed towers).

### How the price is calculated

```
material  = Σ (model grams + purge grams) × price/kg of the assigned spool
energy    = hours × power W / 1000 × kWh price
machine   = hours × (printer price / lifetime h) + hours × maintenance/h
per part  = (material + energy + machine) × (1 + failure %)
cost      = per part × quantity + labor (prep minutes) + fixed extras
price     = cost × (1 + profit %), rounded
```

## Requirements

- Python 3.10+
- [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer) 2.x — does the slicing.
- [ElegooSlicer](https://github.com/elegooofficial/ElegooSlicer) — only for its CC2 profiles
  (plain JSON that the OrcaSlicer CLI can read; Orca ships its own profiles packed).
- [OpenSCAD](https://openscad.org) — optional, for `.scad` models.
- The printer in **LAN Only** mode (network settings on the touchscreen). Without it the CC2 closes its
  local API.

Windows:

```powershell
winget install SoftFever.OrcaSlicer Elegoo.ElegooSlicer OpenSCAD.OpenSCAD.Nightly
```

Program paths are detected automatically (PATH and the usual install folders). If yours are elsewhere,
set them in `config.json` → `"rutas"` or with the `TALLER3D_ORCASLICER`, `TALLER3D_OPENSCAD` and
`TALLER3D_PERFILES` environment variables. Developed and used daily on Windows; Linux and macOS paths
are included but less tested — reports welcome.

## Getting started

```bash
git clone https://github.com/LucianoLoyola/taller3d.git
cd taller3d
pip install -r requirements.txt
cp config.example.json config.json   # then fill in the printer IP and access code
python -m taller3d                   # → http://127.0.0.1:8790/
```

The access code is shown on the printer screen. Without `config.json` the app still opens (quotes and
inventory work; printer features are disabled).

`config.json` options:

| Key | What for |
|---|---|
| `host`, `access_code` | Printer IP and access code. |
| `lan` | `true` to listen on all interfaces and allow devices on your private network (a Raspberry Pi, your phone…). Default: localhost only. |
| `puerto` | Port (default 8790). |
| `rutas` | `orcaslicer`, `openscad`, `perfiles_elegoo` if they aren't found automatically. |
| `acceso_emails` | Only for remote access through Cloudflare (below). |

**Windows extras:** `scripts\instalar.ps1` installs the dependencies and adds a desktop shortcut that
opens the app in its own window; `scripts\arranque_sistema.ps1` registers a scheduled task that starts
the server with Windows, before logging in.

## Command line

```bash
python imprimir.py model.stl --capa 0.2 --relleno 15            # slice and estimate only
python imprimir.py model.3mf --filamento "Elegoo PLA @ECC2,Elegoo PLA @ECC2" \
       --colores "#2f5fa8,#ffffff" --purga ahorro                # two colors, eco purge
python imprimir.py model.stl --soportes --enviar                # slice and print

python editar.py info    model.stl                              # size, volume, fits the bed?
python editar.py escalar model.stl --x 80 --uniforme            # 80 mm wide, proportional
python editar.py agujero model.stl --a 20 --b 15 --d 5.2        # through hole
python editar.py separar project.3mf                            # one STL per object

python calibrar.py temperatura|pa|retraccion|flujo|velocidad    # calibration prints
```

The CLI and the UI are in Spanish for now; translations are welcome.

## Security

By default the server listens only on `127.0.0.1` and has no password. Don't expose it directly to the
internet. To use it away from home, either reach your PC through a VPN (e.g. Tailscale) or publish it
with **Cloudflare Tunnel + Cloudflare Access**: `scripts/tunel.ps1` creates the tunnel, and the app
additionally verifies the Access JWT and an email allow-list (`taller3d/acceso.py`), failing closed.
Copy `cloudflare/acceso.example.json` to `cloudflare/acceso.json` to configure it.

`config.json`, `data/` and the tunnel credentials are git-ignored.

## How it talks to the printer

Through [pycentauri](https://github.com/brandonrthomas/pycentauri): MQTT on port 1883 for control,
HTTP on port 80 for uploads and MJPEG on port 8080 for the camera.

## Project layout

```
taller3d/
  app.py           FastAPI server and API
  slicer.py        OpenSCAD → OrcaSlicer CLI → G-code analysis (time, filament, purge)
  purga.py         CC2 purge volumes (ElegooSlicer formula + Elegoo rules, eco mode)
  presupuesto.py   cost calculation
  consumo.py       automatic inventory deduction
  seguridad.py     start-of-print watchdog
  timelapse.py     per-layer camera timelapse
  miniatura.py     printer-screen thumbnail from the toolpaths
  multicolor.py    build multicolor 3MF files from separate parts
  malla.py         mesh editing (trimesh + manifold3d)
  acceso.py        remote access check (Cloudflare Access)
  static/          UI (plain HTML/JS/CSS, no build step)
imprimir.py, editar.py, calibrar.py   command line tools
modelos/calibracion/                  parametric calibration models (OpenSCAD)
scripts/                              Windows install, startup task, Cloudflare tunnel
```

## Contributing

Have a different printer? A Bambu, a Prusa, another Elegoo? The parts that are printer-specific are
small and listed in [CONTRIBUTING.md](CONTRIBUTING.md). Issues and pull requests are welcome.

## License

[MIT](LICENSE) © Luciano Loyola. Not affiliated with Elegoo.
