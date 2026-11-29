"""Asistente de preguntas con PDF.

Lee PDF de una ruta local, recibe una pregunta tipo test y devuelve las
respuestas correctas y su posición numerada, basándose solo en los PDF.

Arranque:  streamlit run app.py
"""
import json
import math
import os
import re
import time
import uuid
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from llamada_con_plazo import PlazoAgotado, generar_con_plazo

from prompt import (SYSTEM_PROMPT, SYSTEM_PROMPT_REVISION, construir_contenido,
                    construir_contenido_revision, construir_mensaje)

HISTORIAL = Path(__file__).parent / "historial.json"

# Prefijo de opción que se elimina: viñetas, "- ", "a)", "A.", "1.", "12)" (con espacio detrás).
PREFIJO = re.compile(r"^\s*(?:[•□☐☑▪●]\s*|[-*]\s+|(?:[A-Za-z]|\d{1,2})[.)]\s+)")

# Ajustes opcionales (análisis visual y revisión). Todos son opcionales: se pueden cambiar en .env con estos nombres.
VISUAL_DEFECTOS = {
    "MAX_IMAGENES": 24,       # máximo de páginas enviadas como imagen en cada consulta
    "IMG_DPI": 150,           # resolución al convertir la página en imagen
    "IMG_LADO_MAX": 1600,     # píxeles del lado mayor de la imagen
    "IMG_CALIDAD": 85,        # calidad JPEG (1-100)
    "MAX_MB_IMAGENES": 12,    # tope total de imágenes por consulta (la API admite 20 MB por solicitud)
    "TEXTO_MIN_PAGINA": 200,  # una página con menos caracteres se trata como visual
    "AREA_IMG_MIN": 5,        # % de la página cubierto por imágenes a partir del cual es visual
    "DIBUJOS_MIN": 25,        # nº de trazos vectoriales (tablas, esquemas, gráficos) para ser visual
    "VERIFICAR_RECHAZOS": 1,  # 1 = en respuestas múltiples, una segunda consulta revisa las opciones rechazadas; 0 = no
    "TIMEOUT_S": 45,          # espera base por modelo; se amplía 4 s por cada imagen (máx. 180 s)
}
TIMEOUT_S = 45

def _cfg(nombre: str) -> int:
    """Valor entero de un ajuste: .env si existe y es válido; si no, el valor por defecto."""
    try:
        return int(float(os.getenv(nombre, "")))
    except ValueError:
        return VISUAL_DEFECTOS[nombre]


# ---------------------------------------------------------------- lectura del texto
def parsear_pregunta(texto: str) -> tuple[str, list[str]]:
    """Primera línea no vacía = pregunta; las siguientes = opciones (sin prefijo)."""
    lineas = [l.strip() for l in texto.splitlines() if l.strip()]
    if not lineas:
        return "", []
    opciones = []
    for l in lineas[1:]:
        limpia = PREFIJO.sub("", l, count=1).strip()
        opciones.append(limpia or l)
    return lineas[0], opciones


# ---------------------------------------------------------------- lectura de PDF
def listar_pdfs(ruta: str, recursivo: bool) -> list[Path]:
    p = Path(ruta.strip().strip('"')).expanduser()
    if not p.exists():
        raise ValueError("La ruta no existe.")
    if p.is_file():
        if p.suffix.lower() != ".pdf":
            raise ValueError("El archivo indicado no es un PDF.")
        return [p.resolve()]
    patron = p.rglob("*") if recursivo else p.glob("*")
    pdfs = sorted(f.resolve() for f in patron if f.is_file() and f.suffix.lower() == ".pdf")
    if not pdfs:
        raise ValueError("No se encontraron PDF en esa carpeta.")
    return pdfs


def _es_visual(pag, texto: str) -> bool:
    """True si la página puede tener información que get_text() no recoge: poco texto
    (escaneada), imágenes grandes, muchos trazos vectoriales (tablas, esquemas, gráficos),
    anotaciones o campos de formulario. Ante cualquier duda devuelve True."""
    if len(texto) < _cfg("TEXTO_MIN_PAGINA"):
        return True
    try:
        r = pag.rect
        cubierto = 0.0
        for info in pag.get_image_info():
            x0, y0, x1, y1 = info["bbox"]
            ancho = min(x1, r.x1) - max(x0, r.x0)
            alto = min(y1, r.y1) - max(y0, r.y0)
            if ancho > 0 and alto > 0:
                cubierto += ancho * alto
        if cubierto >= r.width * r.height * _cfg("AREA_IMG_MIN") / 100:
            return True
        try:
            dibujos = pag.get_cdrawings()
        except AttributeError:  # PyMuPDF antiguo
            dibujos = pag.get_drawings()
        if len(dibujos) >= _cfg("DIBUJOS_MIN"):
            return True
        return pag.first_annot is not None or pag.first_widget is not None
    except Exception:
        return True


def _en_blanco(fitz, pag) -> bool:
    """Página sin texto cuya imagen es prácticamente blanca (no puede contener información)."""
    try:
        pix = pag.get_pixmap(dpi=24, colorspace=fitz.csGRAY, alpha=False)
        return min(pix.samples) >= 250
    except Exception:
        return False


def cargar_pdfs(ruta: str, recursivo: bool) -> tuple[list[dict], list[str]]:
    """Devuelve (páginas, avisos). Cada página: {archivo, pagina, texto, visual, ruta_pdf}.
    No se descarta ninguna página con contenido: las que tienen poco o ningún texto
    (escaneadas, imágenes, tablas) se marcan como 'visual' y se envían también como imagen."""
    import pymupdf as fitz  # PyMuPDF

    paginas, avisos = [], []
    for pdf in listar_pdfs(ruta, recursivo):
        try:
            with open(pdf, "rb") as f:
                if not f.read(5).startswith(b"%PDF"):
                    avisos.append(f"{pdf.name}: no es un PDF válido, se omite.")
                    continue
            doc = fitz.open(pdf)
        except Exception as e:
            avisos.append(f"{pdf.name}: no se pudo abrir ({e}).")
            continue
        sin_texto = en_blanco = 0
        for n, pag in enumerate(doc, start=1):
            t = pag.get_text().strip()
            if not t and _en_blanco(fitz, pag):
                en_blanco += 1
                continue
            if not t:
                sin_texto += 1
            paginas.append({
                "archivo": pdf.name, "pagina": n, "texto": t,
                "visual": _es_visual(pag, t), "ruta_pdf": str(pdf),
            })
        if sin_texto:
            avisos.append(f"{pdf.name}: {sin_texto} página(s) sin texto extraíble (¿escaneadas?); se analizarán como imagen.")
        if en_blanco:
            avisos.append(f"{pdf.name}: {en_blanco} página(s) en blanco omitida(s).")
        doc.close()
    if not paginas:
        raise ValueError("Ningún PDF contenía páginas con contenido.")
    return paginas, avisos


def seleccionar_fragmentos(paginas, pregunta, opciones, max_chars, max_imagenes=None):
    """Si el material cabe lo manda todo; si no, las páginas más relevantes (y sus vecinas).
    Las páginas visuales no se descartan por no coincidir con las palabras de la pregunta:
    entran con su imagen (clave 'con_imagen') hasta el límite de imágenes por consulta,
    empezando por las más cercanas al texto relevante."""
    if max_imagenes is None:
        max_imagenes = _cfg("MAX_IMAGENES")
    n = len(paginas)
    visuales = [i for i, p in enumerate(paginas) if p.get("visual")]
    cabe_texto = sum(len(p["texto"]) for p in paginas) <= max_chars
    if cabe_texto and len(visuales) <= max_imagenes:
        return [dict(p, con_imagen=bool(p.get("visual"))) for p in paginas], False

    texto_q = (pregunta + " " + " ".join(opciones)).lower()
    palabras = {w for w in re.findall(r"\w+", texto_q) if len(w) >= 4}
    minus = [p["texto"].lower() for p in paginas]
    df = {w: sum(1 for t in minus if w in t) for w in palabras}
    pesos = {w: math.log(1 + n / d) for w, d in df.items() if d}  # palabras raras pesan más
    puntos = [sum(pesos[w] for w in pesos if w in t) for t in minus]

    if cabe_texto:  # todo el texto cabe; solo hay que acotar las imágenes
        elegidas = set(range(n))
    else:
        elegidas, total = set(), 0
        for i in sorted(range(n), key=lambda k: puntos[k], reverse=True):
            if puntos[i] == 0 or total >= max_chars:
                break
            for j in (i, i - 1, i + 1):
                if (0 <= j < n and j not in elegidas
                        and paginas[j]["archivo"] == paginas[i]["archivo"]
                        and total + len(paginas[j]["texto"]) <= max_chars):
                    elegidas.add(j)
                    total += len(paginas[j]["texto"])
        if not elegidas:  # ninguna coincidencia: las primeras páginas
            for j in range(n):
                if total + len(paginas[j]["texto"]) > max_chars:
                    break
                elegidas.add(j)
                total += len(paginas[j]["texto"])

    def afinidad(i):  # relevancia de una página visual: su texto y el de sus vecinas
        vecinas = sum(puntos[j] for j in (i - 1, i + 1)
                      if 0 <= j < n and paginas[j]["archivo"] == paginas[i]["archivo"])
        return puntos[i] + 0.5 * vecinas

    prioridad = sorted(visuales, key=lambda i: (i not in elegidas, -afinidad(i), i))
    con_imagen = set(prioridad[:max_imagenes])

    total = sum(len(paginas[i]["texto"]) for i in elegidas)
    salida = []
    for i in sorted(elegidas | con_imagen):
        p = dict(paginas[i], con_imagen=i in con_imagen)
        if i not in elegidas:  # entra solo por su imagen: su texto va únicamente si cabe
            if total + len(p["texto"]) <= max_chars:
                total += len(p["texto"])
            else:
                p["texto"] = ""
        salida.append(p)
    return salida, len(salida) < n or len(con_imagen) < len(visuales)


def preparar_imagenes(fragmentos: list[dict], info: dict | None = None) -> list[dict]:
    """Convierte en JPEG las páginas marcadas con 'con_imagen' y devuelve copias de los
    fragmentos con la clave 'imagen'. Respeta un tope de bytes total; si una página no se
    puede renderizar o no cabe, sigue como texto (o se omite si no tenía texto).
    El renderizado está cacheado (cache_imgs.py): la misma página no se vuelve a convertir."""
    from cache_imgs import jpeg_pagina

    info = info if info is not None else {}
    dpi, lado, calidad = _cfg("IMG_DPI"), _cfg("IMG_LADO_MAX"), _cfg("IMG_CALIDAD")
    tope = _cfg("MAX_MB_IMAGENES") * 1024 * 1024
    usado, omitidas, salida = 0, [], []
    for f in fragmentos:
        if not (f.get("con_imagen") and f.get("ruta_pdf")):
            salida.append(f)
            continue
        try:
            mt = os.path.getmtime(f["ruta_pdf"])
            datos = jpeg_pagina(f["ruta_pdf"], mt, f["pagina"], dpi, lado, calidad)
            if usado + len(datos) > tope:  # último intento, más ligero
                datos = jpeg_pagina(f["ruta_pdf"], mt, f["pagina"], dpi, int(lado * 0.75), max(50, calidad - 25))
            if usado + len(datos) > tope:
                raise ValueError("supera el tope de tamaño")
        except Exception:
            omitidas.append(f"{f['archivo']} p. {f['pagina']}")
            if f.get("texto"):
                salida.append(dict(f, imagen=None))
            continue
        usado += len(datos)
        salida.append(dict(f, imagen=datos, mime_imagen="image/jpeg"))
    info.update(
        imagenes=sum(1 for f in salida if f.get("imagen")),
        bytes_imagenes=usado,
        imagenes_omitidas=omitidas,
    )
    return salida


# ---------------------------------------------------------------- IA
def extraer_json(texto: str) -> dict:
    texto = texto.strip()
    texto = re.sub(r"^```(?:json)?|```$", "", texto, flags=re.MULTILINE).strip()
    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        i, j = texto.find("{"), texto.rfind("}")
        if i != -1 and j > i:
            return json.loads(texto[i : j + 1])
        raise


def validar_y_calcular(data: dict, opciones: list[str]) -> dict:
    """Valida la respuesta de la IA y calcula posiciones y textos en el programa."""
    if not isinstance(data, dict) or not isinstance(data.get("encontrado"), bool):
        raise ValueError("Falta el campo booleano 'encontrado'.")
    resumen = str(data.get("resumen", ""))
    if not data["encontrado"]:
        return {"encontrado": False, "tipo": None, "posiciones": [], "respuestas": [], "analisis": [], "resumen": resumen}

    tipo = data.get("tipo")
    if tipo not in ("unica", "multiple"):
        raise ValueError("'tipo' debe ser 'unica' o 'multiple'.")
    n = len(opciones)
    analisis = data.get("analisis")
    if not isinstance(analisis, list):
        raise ValueError("'analisis' debe ser una lista.")
    por_pos = {}
    for a in analisis:
        pos = a.get("posicion") if isinstance(a, dict) else None
        if not isinstance(pos, int) or not 1 <= pos <= n or pos in por_pos or not isinstance(a.get("correcta"), bool):
            raise ValueError(f"Entrada de análisis inválida o repetida (posición {pos}).")
        por_pos[pos] = a
    if set(por_pos) != set(range(1, n + 1)):
        raise ValueError(f"Debe haber exactamente una entrada de análisis por cada opción (1 a {n}).")
    posiciones = sorted(p for p, a in por_pos.items() if a["correcta"])
    if not posiciones:
        raise ValueError("Ninguna opción marcada como correcta con 'encontrado' en true.")
    if tipo == "unica" and len(posiciones) != 1:
        raise ValueError("En 'unica' debe haber exactamente una opción correcta.")

    return {
        "encontrado": True,
        "tipo": tipo,
        "posiciones": posiciones,
        "respuestas": [opciones[p - 1] for p in posiciones],
        "analisis": [
            {
                "posicion": p,
                "texto": opciones[p - 1],
                "correcta": por_pos[p]["correcta"],
                "motivo": str(por_pos[p].get("motivo", "")),
                "cita": str(por_pos[p].get("cita", "")),
                "archivo": str(por_pos[p].get("archivo", "")),
                "pagina": por_pos[p].get("pagina"),
            }
            for p in range(1, n + 1)
        ],
        "resumen": resumen,
    }


def _a_contenido(types, partes: list):
    """Partes neutrales (str o {'imagen','mime'}) -> contenido para el SDK de Gemini."""
    partes = [
        types.Part.from_bytes(data=p["imagen"], mime_type=p["mime"]) if isinstance(p, dict) else p
        for p in partes
    ]
    return partes[0] if len(partes) == 1 else partes


def _normalizar(t: str) -> str:
    """Minúsculas, sin puntuación ni saltos de línea ni guiones de fin de línea (para comparar citas)."""
    t = re.sub(r"(?<=\w)-\s+(?=\w)", "", t)
    return re.sub(r"\W+", " ", t.lower()).strip()


def _localizar_cita(cita: str, fragmentos: list[dict], archivo, pagina):
    """(archivo, página) donde la cita aparece literalmente en el texto extraído, o None.
    Prefiere la página indicada por el modelo. Una cita inventada no se encuentra."""
    c = _normalizar(cita or "")
    if len(c) < 12:
        return None
    hallazgos = [(f["archivo"], f["pagina"]) for f in fragmentos if c in _normalizar(f.get("texto") or "")]
    if (archivo, pagina) in hallazgos:
        return (archivo, pagina)
    return hallazgos[0] if hallazgos else None


def revisar_rechazos(client, types, modelo, pregunta, opciones, fragmentos, data, resultado) -> list[int]:
    """Segunda consulta, solo en respuestas múltiples: pide buscar en todo el material apoyo para las
    opciones rechazadas. Corrige 'data' (en el sitio) únicamente si la cita devuelta aparece
    literalmente en el texto del material (la consulta va solo con texto, sin imágenes).
    Devuelve las posiciones corregidas."""
    rechazadas = [(a["posicion"], a["motivo"]) for a in resultado["analisis"] if not a["correcta"]]
    if resultado["tipo"] != "multiple" or not rechazadas:
        return []
    solo_texto = [dict(f, imagen=None) for f in fragmentos]  # la corrección exige cita textual: sin imágenes es más rápido
    contenido = _a_contenido(types, construir_contenido_revision(pregunta, opciones, solo_texto, rechazadas))
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT_REVISION, temperature=0, response_mime_type="application/json"
    )
    resp = client.models.generate_content(model=modelo, contents=contenido, config=config)
    revision = extraer_json(resp.text or "").get("revision", [])
    por_pos = {a["posicion"]: a for a in data["analisis"]}
    pedidas = {pos for pos, _ in rechazadas}
    cambios = []
    for r in revision if isinstance(revision, list) else []:
        pos = r.get("posicion") if isinstance(r, dict) else None
        if pos not in pedidas or r.get("respaldada") is not True:
            continue
        sitio = _localizar_cita(str(r.get("cita", "")), fragmentos, r.get("archivo"), r.get("pagina"))
        if sitio is None:
            print(f"[IA] Revisión: la opción {pos} no se corrige (la cita no aparece en el material).")
            continue
        por_pos[pos].update(correcta=True, cita=str(r["cita"]), archivo=sitio[0], pagina=sitio[1],
                            motivo=str(r.get("motivo") or "Revisión: el material la respalda."))
        cambios.append(pos)
    return sorted(cambios)


def _es_transitorio(e: Exception) -> bool:
    """Error temporal del servicio (sobrecarga o plazo agotado): merece un reintento rápido."""
    texto = str(e).lower()
    return (getattr(e, "code", None) in (500, 503, 504)
            or any(c in texto for c in ("503", "504", "unavailable", "deadline", "high demand", "timed out", "timeout")))


def consultar_ia(pregunta, opciones, fragmentos, api_key, modelo, info=None):
    from google import genai
    from google.genai import types
    from cache_imgs import obtener_cliente

    print(f"[IA] Iniciando consulta. Modelo base: {modelo}")

    info = info if info is not None else {}
    t0 = time.time()

    fragmentos = preparar_imagenes(fragmentos, info)
    info["t_preparar"] = time.time() - t0

    num_images = info.get("imagenes", 0)

    print(
        f"[IA] {len(fragmentos)} páginas, "
        f"{num_images} como imagen "
        f"({info.get('bytes_imagenes', 0) / 1e6:.1f} MB)"
    )

    # Timeout base de 45 segundos + 2 segundos por imagen.
    espera_s = min(75, _cfg("TIMEOUT_S") + 2 * num_images)

    espera_ms = espera_s * 1000

    print(f"[IA] Tiempo máximo por intento: {espera_s} s")

    client = obtener_cliente(api_key, espera_ms)

    mensaje = _a_contenido(types, construir_contenido(pregunta, opciones, fragmentos))  # texto e imágenes intercalados

    # Razonamiento bajo solo en el modelo principal (los de respaldo pueden no admitir el parámetro).
    # THINKING_LEVEL en .env: "low" (por defecto), "medium", "high"; vacío = desactivado.
    nivel = os.getenv("THINKING_LEVEL", "low").strip()
    principal = (modelo or "").strip().removeprefix("models/")
    base_kwargs = dict(system_instruction=SYSTEM_PROMPT, temperature=0, response_mime_type="application/json")

    def hacer_config(con_pensamiento: bool):
        kw = dict(base_kwargs)
        if con_pensamiento:
            kw["thinking_config"] = types.ThinkingConfig(thinking_level=nivel)
        return types.GenerateContentConfig(**kw)

    # Modelo principal (.env) y respaldos que respondieron en las pruebas. El SDK acepta el nombre
    # con o sin "models/", así que cada modelo se prueba una sola vez.
    modelos_unicos = []
    for m in (
    modelo, "gemini-3.5-flash-lite", "gemini-3-flash-preview", "gemini-flash-lite-latest", "gemma-4-26b-a4b-it"):
        m = (m or "").strip().removeprefix("models/")
        if m and m not in modelos_unicos:
            modelos_unicos.append(m)

    ultimo_error = None
    t_modelos, intentos = time.time(), 0

    for m in modelos_unicos:
        con_pensamiento = bool(nivel) and m == principal
        for vuelta in range(3):  # reintento rápido ante errores temporales o si el parámetro de razonamiento no se admite
            t_m = time.time()
            try:
                print(f"[IA] Probando modelo: '{m}'" + (" (razonamiento " + nivel + ")" if con_pensamiento else "") + "...")
                intentos += 1
                resp = client.models.generate_content(model=m, contents=mensaje, config=hacer_config(con_pensamiento))
                um = getattr(resp, "usage_metadata", None)
                print(f"[IA] ¡Éxito con '{m}' en {time.time() - t_m:.1f} s · "
                      f"tokens entrada={getattr(um, 'prompt_token_count', '?')} "
                      f"salida={getattr(um, 'candidates_token_count', '?')} "
                      f"pensamiento={getattr(um, 'thoughts_token_count', '?')}")
                data = extraer_json(resp.text or "")
                resultado = validar_y_calcular(data, opciones)
                info.update(modelo=m, intentos=intentos, t_analisis=time.time() - t_modelos)
                if _cfg("VERIFICAR_RECHAZOS"):
                    t_rev = time.time()
                    try:  # un fallo de la revisión nunca invalida el primer análisis
                        cambios = revisar_rechazos(client, types, m, pregunta, opciones, fragmentos, data, resultado)
                        if cambios:
                            resultado = validar_y_calcular(data, opciones)
                            info["revisadas"] = cambios
                            print(f"[IA] La revisión corrigió las opciones: {cambios}")
                    except Exception as e:
                        print(f"[IA] Revisión de rechazos omitida: {e}")
                    info["t_revision"] = time.time() - t_rev
                print("[IA] Tiempos: preparar {:.1f} s · análisis {:.1f} s ({} intento/s) · revisión {:.1f} s".format(
                    info["t_preparar"], info["t_analisis"], intentos, info.get("t_revision", 0.0)))
                return resultado

            except Exception as e:
                print(f"[IA] El modelo '{m}' falló tras {time.time() - t_m:.1f} s: {str(e)[:200]}")
                ultimo_error = e
                if isinstance(e, PlazoAgotado):
                  break  # no reintentar el mismo modelo: pasar al siguiente
                texto = str(e).lower()
                if getattr(e, "code", None) == 413 or "request entity too large" in texto or "payload size" in texto:
                    raise RuntimeError(
                        "La solicitud con imágenes es demasiado grande para la API. "
                        "Reduce MAX_IMAGENES o MAX_MB_IMAGENES en el archivo .env."
                    ) from e
                if con_pensamiento and ("thinking" in texto or "invalid_argument" in texto):
                    con_pensamiento = False  # este modelo no admite el parámetro: repetir sin él
                    continue
                if _es_transitorio(e) and vuelta == 0:
                    time.sleep(2)  # sobrecarga puntual: un reintento rápido antes de cambiar de modelo
                    continue
                break  # error no recuperable (cuota, JSON inválido, etc.): siguiente modelo

    raise RuntimeError(f"Ninguno de los modelos pudo procesar la solicitud. Último error: {ultimo_error}")

# ---------------------------------------------------------------- historial
def leer_historial() -> list[dict]:
    try:
        return json.loads(HISTORIAL.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def guardar_historial(h: list[dict]) -> None:
    tmp = HISTORIAL.with_suffix(".tmp")
    tmp.write_text(json.dumps(h, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(HISTORIAL)


# ---------------------------------------------------------------- interfaz
def mostrar_resultado(st, e: dict) -> None:
    r = e["resultado"]
    st.divider()
    st.caption(f"{e['fecha']} · {e.get('ruta', '')}")
    st.markdown(f"**Pregunta:** {e['pregunta']}")
    if not r["encontrado"]:
        st.warning("No encontrado en los PDF. " + r.get("resumen", ""))
        return
    st.subheader("Respuesta única" if r["tipo"] == "unica" else "Respuesta múltiple")
    st.markdown("**Respuestas correctas**")
    st.code("\n".join(r["respuestas"]), language=None)  # el icono de la esquina copia el texto
    st.markdown("**Posiciones**")
    st.markdown(f"## {', '.join(map(str, r['posiciones']))}")
    st.code(", ".join(map(str, r["posiciones"])), language=None)
    if r.get("resumen"):
        st.info(r["resumen"])
    with st.expander("Análisis de cada opción"):
        for a in r["analisis"]:
            marca = "✅" if a["correcta"] else "❌"
            st.markdown(f"{marca} **{a['posicion']}.** {a['texto']}")
            if a["motivo"]:
                st.markdown(f"> {a['motivo']}")
            if a["cita"]:
                st.caption(f"«{a['cita']}» — {a['archivo']}, p. {a['pagina']}")
            elif a["correcta"] and a["archivo"]:  # evidencia visual sin texto que citar
                st.caption(f"Fuente: {a['archivo']}, p. {a['pagina']}")


def main() -> None:
    import streamlit as st

    try:
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).parent / ".env", override=True)
    except ImportError:
        pass
    api_key = os.getenv("GEMINI_API_KEY", "")
    modelo = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    max_chars = int(os.getenv("MAX_CHARS", "60000"))

    st.set_page_config(page_title="Asistente de preguntas con PDF", page_icon="📄", layout="wide")
    st.title("📄 Asistente de preguntas con PDF")
    for k, v in (("paginas", []), ("avisos", []), ("actual", None)):
        st.session_state.setdefault(k, v)

    # --- barra lateral: material e historial
    with st.sidebar:
        st.header("Material")
        st.caption(f"Modelo: {modelo}")
        if "carpeta" not in st.session_state:
            st.session_state.carpeta = tempfile.mkdtemp(prefix="pdfs_")

        subidos = st.file_uploader("Sube tus PDFs", type="pdf", accept_multiple_files=True)
        if st.button("Cargar", use_container_width=True):
            if not subidos:
                st.warning("Selecciona al menos un PDF.")
            else:
                carpeta = Path(st.session_state.carpeta)
                shutil.rmtree(carpeta, ignore_errors=True)
                carpeta.mkdir(parents=True)
                for f in subidos:
                    (carpeta / Path(f.name).name).write_bytes(f.getvalue())
                try:
                    with st.spinner("Leyendo PDF..."):
                        paginas, avisos = cargar_pdfs(str(carpeta), False)
                    st.session_state.update(paginas=paginas, avisos=avisos, ruta="PDFs subidos")
                except ValueError as e:
                    st.session_state.update(paginas=[], avisos=[])
                    st.error(str(e))
        if st.session_state.paginas:
            pdfs = {p["archivo"] for p in st.session_state.paginas}
            vis = sum(1 for p in st.session_state.paginas if p.get("visual"))
            st.success(f"{len(pdfs)} PDF · {len(st.session_state.paginas)} páginas ({vis} con contenido visual)")
        for a in st.session_state.avisos:
            st.warning(a)

        st.header("Historial")
        historial = leer_historial()
        for e in reversed(historial[-30:]):
            pos = ", ".join(map(str, e["resultado"]["posiciones"])) or "—"
            if st.button(f"{e['fecha'][5:16]} · {pos}", key=e["id"], help=e["pregunta"][:150], use_container_width=True):
                st.session_state.actual = e
        if historial and st.button("Borrar historial", use_container_width=True):
            guardar_historial([])
            st.session_state.actual = None
            st.rerun()

    # --- pantalla principal
    texto = st.text_area(
        "Pega la pregunta (primera línea) y sus opciones (una por línea)", height=240, key="texto"
    )
    pregunta, opciones = parsear_pregunta(texto)
    if pregunta:
        st.markdown(f"**Vista previa:** {pregunta}")
        for i, o in enumerate(opciones, start=1):
            st.markdown(f"{i}. {o}")

    if st.button("Responder", type="primary"):
        if not st.session_state.paginas:
            st.error("Primero sube y carga tus PDF en la barra lateral.")
        elif not api_key:
            st.error("Falta GEMINI_API_KEY en el archivo .env.")
        elif not pregunta or len(opciones) < 2:
            st.error("Escribe una pregunta y al menos 2 opciones.")
        else:
            fragmentos, recortado = seleccionar_fragmentos(st.session_state.paginas, pregunta, opciones, max_chars)
            if recortado and len(fragmentos) < len(st.session_state.paginas):
                st.warning(f"Material muy grande: se usaron las {len(fragmentos)} páginas más relevantes.")
            vis_total = sum(1 for p in st.session_state.paginas if p.get("visual"))
            vis_enviadas = sum(1 for f in fragmentos if f.get("con_imagen"))
            if vis_enviadas < vis_total:
                st.warning(
                    f"Hay {vis_total} páginas con contenido visual y solo se enviaron {vis_enviadas} como imagen "
                    "(límite MAX_IMAGENES). Súbelo en .env si la respuesta puede estar en otras imágenes."
                )
            try:
                t0 = time.time()
                info = {}
                with st.spinner("Analizando..."):
                    resultado = consultar_ia(pregunta, opciones, fragmentos, api_key, modelo, info)
                st.toast(
                    f"Listo en {time.time() - t0:.0f} s ({len(fragmentos)} páginas, {info.get('imagenes', 0)} como imagen) · "
                    f"{info.get('modelo', '?')} · preparar {info.get('t_preparar', 0):.1f} s, "
                    f"análisis {info.get('t_analisis', 0):.1f} s, revisión {info.get('t_revision', 0):.1f} s"
                )
                if info.get("revisadas"):
                    st.info("La revisión corrigió estas opciones, que el primer análisis había rechazado: "
                            + ", ".join(map(str, info["revisadas"])))
                if info.get("imagenes_omitidas"):
                    st.warning("No se pudieron enviar como imagen: " + ", ".join(info["imagenes_omitidas"]))
                entrada = {
                    "id": str(uuid.uuid4()),
                    "fecha": datetime.now().isoformat(timespec="seconds"),
                    "ruta": st.session_state.get("ruta", ""),
                    "modelo": modelo,
                    "modelo_usado": info.get("modelo"),
                    "pregunta": pregunta,
                    "opciones": opciones,
                    "resultado": resultado,
                }
                h = leer_historial()
                h.append(entrada)
                guardar_historial(h)
                st.session_state.actual = entrada
            except RuntimeError as e:
                st.error(str(e))

    if st.session_state.actual:
        mostrar_resultado(st, st.session_state.actual)


if __name__ == "__main__":
    main()