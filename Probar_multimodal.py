"""Prueba por consola del análisis multimodal (sin Streamlit). No toca historial.json.

Solo comprobación local (sin llamar a Gemini):
    python probar_multimodal.py "Musterpflegeplanung III.pdf" --sin-api --guardar-imagenes imgs

Consulta real a Gemini (usa GEMINI_API_KEY y GEMINI_MODEL de tu .env; la clave no se muestra):
    python probar_multimodal.py "Musterpflegeplanung III.pdf" --pregunta pregunta.txt --paginas 9

pregunta.txt: primera línea = pregunta; siguientes líneas = opciones (como en la app).
"""
import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

AQUI = Path(__file__).parent


def cargar_app():
    for nombre in ("App.py", "app.py"):
        if (AQUI / nombre).exists():
            sys.path.insert(0, str(AQUI))
            spec = importlib.util.spec_from_file_location("app_mod", AQUI / nombre)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    sys.exit("No se encontró App.py junto a este script.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", help="PDF o carpeta")
    ap.add_argument("--sin-api", action="store_true", help="no consultar a Gemini")
    ap.add_argument("--pregunta", help="archivo de texto con la pregunta y sus opciones")
    ap.add_argument("--paginas", type=int, help="nº de páginas esperado (comprobación)")
    ap.add_argument("--guardar-imagenes", help="carpeta donde guardar los JPEG enviados, para revisarlos a ojo")
    a = ap.parse_args()

    try:
        from dotenv import load_dotenv
        load_dotenv(AQUI / ".env", override=True)
    except ImportError:
        pass
    App = cargar_app()

    paginas, avisos = App.cargar_pdfs(a.pdf, True)
    for av in avisos:
        print("AVISO:", av)
    print(f"\n{'archivo':32} {'pág':>4} {'chars':>6} visual")
    for p in paginas:
        print(f"{p['archivo'][:32]:32} {p['pagina']:>4} {len(p['texto']):>6} {'sí' if p['visual'] else '-'}")
    if a.paginas is not None:
        print(f"\nPáginas cargadas: {len(paginas)} (esperadas {a.paginas}) ->", "OK" if len(paginas) == a.paginas else "REVISAR")

    max_chars = int(os.getenv("MAX_CHARS", "60000"))
    pregunta, opciones = App.parsear_pregunta(Path(a.pregunta).read_text(encoding="utf-8")) if a.pregunta else ("", [])
    fragmentos, recortado = App.seleccionar_fragmentos(paginas, pregunta, opciones, max_chars)
    info = {}
    con_imagen = App.preparar_imagenes(fragmentos, info)
    print(f"\nSe enviarían {len(con_imagen)} páginas, {info['imagenes']} como imagen "
          f"({info['bytes_imagenes'] / 1e6:.2f} MB); recortado={recortado}")
    if info["imagenes_omitidas"]:
        print("No se pudieron renderizar:", info["imagenes_omitidas"])
    if a.guardar_imagenes:
        carpeta = Path(a.guardar_imagenes)
        carpeta.mkdir(parents=True, exist_ok=True)
        for f in con_imagen:
            if f.get("imagen"):
                (carpeta / f"{Path(f['archivo']).stem}_p{f['pagina']}.jpg").write_bytes(f["imagen"])
        print("Imágenes guardadas en", carpeta.resolve())

    if a.sin_api:
        return
    if not a.pregunta or len(opciones) < 2:
        sys.exit("Para consultar a Gemini indica --pregunta con una pregunta y al menos 2 opciones.")
    api_key = os.getenv("GEMINI_API_KEY", "")
    if not api_key:
        sys.exit("Falta GEMINI_API_KEY en .env.")

    info = {}
    r = App.consultar_ia(pregunta, opciones, fragmentos, api_key, os.getenv("GEMINI_MODEL", "gemini-3.5-flash"), info)
    print("\nRESULTADO (ya validado por validar_y_calcular):")
    print(json.dumps(r, ensure_ascii=False, indent=2))

    existentes = {(p["archivo"], p["pagina"]) for p in paginas}
    for x in r["analisis"]:
        if x["correcta"] and x["archivo"] and (x["archivo"], x["pagina"]) not in existentes:
            print(f"AVISO: la opción {x['posicion']} cita {x['archivo']} p. {x['pagina']}, que no existe en el material.")
    print("\nPosiciones correctas:", r["posiciones"], "| tipo:", r["tipo"])


if __name__ == "__main__":
    main()