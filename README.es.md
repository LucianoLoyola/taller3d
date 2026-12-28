# Taller 3D

**Panel de control autoalojado para la Elegoo Centauri Carbon 2**: cámara en vivo, control de la
impresora, inventario de filamento, presupuestos con costo real (material + purga + tiempo + luz) y envío
a imprimir con un clic. Corre en tu propia máquina y habla con la impresora por la red local, sin la nube
de Elegoo.

*[Read in English](README.md)*

> Probado con la **Centauri Carbon 2** (firmware 02.01.01.13) y su **Canvas** de 4 bobinas.
> Otras impresoras todavía no están soportadas: [ayudanos a sumar la tuya](CONTRIBUTING.md).

## Funciones

| Sección | Qué hace |
|---|---|
| **Impresora** | Video en vivo, estado, progreso, capa, tiempo restante, temperaturas, pausar/reanudar/detener, luz, estado de las bandejas del Canvas e historial de la propia impresora. |
| **Presupuestar e imprimir** | Subís un STL / 3MF / OBJ / STEP / SCAD (se lamina con OrcaSlicer y los perfiles oficiales de la CC2) o un G-code ya laminado. Muestra tiempo, gramos de modelo y de purga por filamento y el desglose de costo con precio sugerido. «Enviar a imprimir» sube el archivo y lo arranca. |
| **Inventario** | Rollos con marca, material, color, peso restante, precio por kg, densidad, perfil y bandeja del Canvas. El consumo se descuenta solo al terminar cada impresión, aunque se haya lanzado desde la pantalla. |
| **Historial** | Todos los presupuestos y trabajos, para reabrir y recalcular. Timelapse opcional, una foto por capa con la cámara de la impresora. |
| **Configuración** | Precio del kWh, consumo, amortización, mantenimiento, mano de obra, margen por fallas, ganancia, extras y redondeo. |

Además:

- **Multicolor bien calculado.** La CC2 purga con el comando de firmware `M6211 … L<mm>`, que las
  estadísticas del slicer no cuentan. Taller 3D la lee del G-code, la calcula con la fórmula de
  ElegooSlicer más las reglas de Elegoo para la CC2, y tiene un modo *ahorro* que purga ~50 % menos.
- **Miniaturas.** El CLI de OrcaSlicer no genera la vista previa que muestra la pantalla de la impresora;
  Taller 3D la dibuja desde las trayectorias (isométrica, con los colores reales).
- **Vigilancia de seguridad.** Si una impresión arranca sin filamento en el cabezal, la detiene.
- **Herramientas de línea de comandos**: `imprimir.py` (laminar / imprimir), `editar.py` (escalar,
  cortar, agujerear, booleanas, separar 3MF, reparar) y `calibrar.py` (torres de temperatura, pressure
  advance, retracción, caudal y velocidad).

### Cómo se calcula el precio

```
material   = Σ (gramos modelo + gramos purga) × precio/kg del rollo asignado
energía    = horas × consumo W / 1000 × precio kWh
máquina    = horas × (precio impresora / vida útil h) + horas × mantenimiento/h
por pieza  = (material + energía + máquina) × (1 + % fallas)
costo      = por pieza × cantidad + mano de obra (minutos de preparación) + extras fijos
precio     = costo × (1 + % ganancia), redondeado
```

## Requisitos

- Python 3.10+
- [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer) 2.x: es el que lamina.
- [ElegooSlicer](https://github.com/elegooofficial/ElegooSlicer): solo por sus perfiles de la CC2 (JSON que
  el CLI de OrcaSlicer sí lee; los de Orca vienen empaquetados).
- [OpenSCAD](https://openscad.org): opcional, para modelos `.scad`.
- La impresora en modo **LAN Only** (configuración de red en la pantalla). Sin ese modo la CC2 cierra su
  API local.

En Windows:

```powershell
winget install SoftFever.OrcaSlicer Elegoo.ElegooSlicer OpenSCAD.OpenSCAD.Nightly
```

Las rutas de los programas se detectan solas (PATH y carpetas de instalación habituales). Si los tenés en
otro lado, ponelas en `config.json` → `"rutas"` o en las variables `TALLER3D_ORCASLICER`,
`TALLER3D_OPENSCAD` y `TALLER3D_PERFILES`. Se desarrolla y usa todos los días en Windows; las rutas de
Linux y macOS están, pero menos probadas.

## Cómo empezar

```bash
git clone https://github.com/LucianoLoyola/taller3d.git
cd taller3d
pip install -r requirements.txt
cp config.example.json config.json   # completá la IP y el código de acceso de la impresora
python -m taller3d                   # → http://127.0.0.1:8790/
```

El código de acceso aparece en la pantalla de la impresora. Sin `config.json` la app abre igual
(presupuestos e inventario funcionan; lo de la impresora queda desactivado).

Opciones de `config.json`:

| Clave | Para qué |
|---|---|
| `host`, `access_code` | IP y código de acceso de la impresora. |
| `lan` | `true` para escuchar en todas las interfaces y dejar entrar a los equipos de tu red privada (una Raspberry Pi, el celular…). Por defecto, solo localhost. |
| `puerto` | Puerto (por defecto 8790). |
| `rutas` | `orcaslicer`, `openscad`, `perfiles_elegoo`, si no se encuentran solos. |
| `acceso_emails` | Solo para el acceso remoto con Cloudflare (abajo). |

**Extras para Windows:** `scripts\instalar.ps1` instala las dependencias y crea un acceso directo que abre
la app en su propia ventana; `scripts\arranque_sistema.ps1` registra una tarea que arranca el servidor con
Windows, antes de iniciar sesión.

## Línea de comandos

```bash
python imprimir.py pieza.stl --capa 0.2 --relleno 15            # solo laminar y estimar
python imprimir.py pieza.3mf --filamento "Elegoo PLA @ECC2,Elegoo PLA @ECC2" \
       --colores "#2f5fa8,#ffffff" --purga ahorro                # dos colores, purga ahorro
python imprimir.py pieza.stl --soportes --enviar                # laminar e imprimir

python editar.py info    pieza.stl                              # medidas, volumen, ¿entra en la cama?
python editar.py escalar pieza.stl --x 80 --uniforme            # 80 mm de ancho, proporcional
python editar.py agujero pieza.stl --a 20 --b 15 --d 5.2        # agujero pasante
python editar.py separar proyecto.3mf                           # un STL por objeto

python calibrar.py temperatura|pa|retraccion|flujo|velocidad    # piezas de calibración
```

## Seguridad

Por defecto el servidor escucha solo en `127.0.0.1` y no tiene contraseña. No lo expongas directo a
internet. Para usarlo fuera de casa, entrá a tu PC por una VPN (por ejemplo Tailscale) o publicalo con
**Cloudflare Tunnel + Cloudflare Access**: `scripts/tunel.ps1` crea el túnel, y la app además verifica el
JWT de Access y una lista de mails permitidos (`taller3d/acceso.py`); ante cualquier duda, rechaza.
Para configurarlo, copiá `cloudflare/acceso.example.json` a `cloudflare/acceso.json`.

`config.json`, `data/` y las credenciales del túnel están en `.gitignore`.

## Cómo habla con la impresora

Con [pycentauri](https://github.com/brandonrthomas/pycentauri): MQTT en el puerto 1883 para el control,
HTTP en el 80 para subir archivos y MJPEG en el 8080 para la cámara.

## Colaborar

¿Tenés otra impresora? ¿Una Bambu, una Prusa, otra Elegoo? Las partes que dependen de la impresora son
pocas y están en [CONTRIBUTING.md](CONTRIBUTING.md). Issues y pull requests, bienvenidos.

## Licencia

[MIT](LICENSE) © Luciano Loyola. Sin relación con Elegoo.
