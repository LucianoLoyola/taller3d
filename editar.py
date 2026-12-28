"""Editar modelos descargados (STL/3MF/OBJ) desde la terminal.

Ejemplos:
  py editar.py info modelos/pieza.stl
  py editar.py escalar modelos/pieza.stl --factor 1.5
  py editar.py escalar modelos/pieza.stl --x 80 --uniforme          # 80 mm de ancho, proporcional
  py editar.py escalar modelos/pieza.stl --z 12                      # solo cambia la altura
  py editar.py rotar   modelos/pieza.stl --x 90
  py editar.py espejar modelos/pieza.stl --eje x
  py editar.py cortar  modelos/pieza.stl --eje z --en 10 --conservar abajo
  py editar.py agujero modelos/pieza.stl --a 20 --b 15 --d 5.2       # pasante vertical en x=20,y=15
  py editar.py agujero modelos/pieza.stl --a 0 --b 5 --d 3 --eje x --prof 8
  py editar.py restar  modelos/pieza.stl modelos/forma.stl --mover 10,0,0
  py editar.py unir    modelos/pieza.stl modelos/agregado.stl
  py editar.py reparar modelos/pieza.stl
  py editar.py separar modelos/proyecto.3mf                          # un STL por objeto
  py editar.py vista   modelos/pieza.stl [--angulo iso|frente|lado|arriba]

Por defecto guarda en <nombre>_editado.stl junto al original (usar -o para otro nombre)
y siempre deja la pieza apoyada en la cama. Sin -o, una edición sobre un *_editado.stl
lo sobrescribe, así se pueden encadenar cambios.
"""
import argparse
import json
import sys
from pathlib import Path

from taller3d import malla


def _salida(entrada: Path, args) -> Path:
    if args.o:
        return Path(args.o)
    stem = entrada.stem if entrada.stem.endswith("_editado") else f"{entrada.stem}_editado"
    return entrada.with_name(stem + ".stl")


def _terna(txt: str) -> list[float]:
    v = [float(x) for x in txt.split(",")]
    if len(v) != 3:
        raise argparse.ArgumentTypeError("usar dx,dy,dz")
    return v


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def nuevo(nombre, **kw):
        p = sub.add_parser(nombre, **kw)
        p.add_argument("modelo")
        p.add_argument("-o", help="archivo de salida")
        return p

    nuevo("info").add_argument("--densidad", type=float, default=1.24)
    p = nuevo("escalar")
    p.add_argument("--factor", type=float)
    p.add_argument("--x", type=float); p.add_argument("--y", type=float); p.add_argument("--z", type=float)
    p.add_argument("--uniforme", action="store_true")
    p = nuevo("rotar")
    p.add_argument("--x", type=float, default=0); p.add_argument("--y", type=float, default=0)
    p.add_argument("--z", type=float, default=0)
    nuevo("espejar").add_argument("--eje", choices="xyz", required=True)
    p = nuevo("cortar")
    p.add_argument("--eje", choices="xyz", default="z")
    p.add_argument("--en", type=float, required=True, help="coordenada absoluta del corte (mm)")
    p.add_argument("--conservar", choices=["abajo", "arriba"], default="abajo")
    p = nuevo("agujero")
    p.add_argument("--a", type=float, required=True); p.add_argument("--b", type=float, required=True)
    p.add_argument("--d", type=float, required=True, help="diámetro (mm)")
    p.add_argument("--eje", choices="xyz", default="z")
    p.add_argument("--desde", type=float); p.add_argument("--prof", type=float)
    for op in ("restar", "unir", "intersecar"):
        p = nuevo(op)
        p.add_argument("otro")
        p.add_argument("--mover", type=_terna, default=[0, 0, 0], help="desplazar el segundo modelo dx,dy,dz")
    nuevo("reparar")
    nuevo("separar")
    nuevo("apoyar")
    nuevo("vista").add_argument("--angulo", choices=["iso", "frente", "lado", "arriba"], default="iso")

    args = ap.parse_args()
    entrada = Path(args.modelo)
    try:
        if args.cmd == "vista":
            png = Path(args.o) if args.o else entrada.with_suffix(f".{args.angulo}.png")
            print(malla.vista(entrada, png, args.angulo))
            return
        if args.cmd == "separar":
            carpeta = Path(args.o) if args.o else entrada.with_name(entrada.stem + "_partes")
            for i, (nombre, parte) in enumerate(malla.objetos(entrada), 1):
                destino = malla.guardar(malla.apoyar(parte), carpeta / f"{i:02d}_{nombre.replace('/', '_')}.stl")
                tam = " × ".join(f"{v:.1f}" for v in parte.bounds[1] - parte.bounds[0])
                print(f"{destino.name}: {tam} mm")
            return
        m = malla.cargar(entrada)
        if args.cmd == "info":
            print(json.dumps(malla.info(m, args.densidad), ensure_ascii=False, indent=1))
            return
        if args.cmd == "escalar":
            m = malla.escalar(m, args.factor, args.x, args.y, args.z, args.uniforme)
        elif args.cmd == "rotar":
            m = malla.rotar(m, args.x, args.y, args.z)
        elif args.cmd == "espejar":
            m = malla.espejar(m, args.eje)
        elif args.cmd == "cortar":
            m = malla.cortar(m, args.eje, args.en, args.conservar)
        elif args.cmd == "agujero":
            m = malla.agujero(m, args.a, args.b, args.d, args.eje, args.desde, args.prof)
        elif args.cmd in ("restar", "unir", "intersecar"):
            otro = malla.mover(malla.cargar(args.otro), *args.mover)
            m = malla.booleana(m, otro, args.cmd)
        elif args.cmd == "reparar":
            m = malla.reparar(m)
        m = malla.apoyar(m, centrar=args.cmd not in ("cortar", "agujero", "restar", "unir", "intersecar"))
        destino = malla.guardar(m, _salida(entrada, args))
        i = malla.info(m)
        print(f"Guardado: {destino}")
        print(f"Tamaño: {i['tamaño_mm'][0]} × {i['tamaño_mm'][1]} × {i['tamaño_mm'][2]} mm"
              f" · cerrada: {'sí' if i['cerrada'] else 'NO'}"
              f"{'' if i['entra_en_cama'] else ' · ¡NO ENTRA EN LA CAMA!'}")
    except malla.MallaError as e:
        sys.exit(f"Error: {e}")


if __name__ == "__main__":
    main()
