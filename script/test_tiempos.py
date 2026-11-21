import os
import time

from dotenv import load_dotenv

load_dotenv(override=True)

from google import genai
from google.genai import types

import App

RUTA = r"Z:\Pfleger_Basis_Kurs\Modul6\Basale Stimulation I.pdf"  # cámbialo
PREGUNTA = "Thrombose-Strümpfe müssen nach jedem Tragen ausgewechselt und entsorgt werden. Daher ist eine Anschaffung in ausreichender Stückzahl empfehlenswert."
OPCIONES = ["Wahr", "Falsch"]
MODELO = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")

client = genai.Client(
    api_key=os.getenv("GEMINI_API_KEY"),
    http_options=types.HttpOptions(timeout=180000, retry_options=types.HttpRetryOptions(attempts=1)),
)
print("RUTA:", repr(RUTA), "| existe:", os.path.exists(RUTA))
paginas, _ = App.cargar_pdfs(RUTA, False)
frag, _ = App.seleccionar_fragmentos(paginas, PREGUNTA, OPCIONES, int(os.getenv("MAX_CHARS", "60000")))
con_img = App.preparar_imagenes(frag, {})
sin_img = [dict(f, imagen=None, con_imagen=False) for f in con_img]


def probar(nombre, fragmentos, thinking=None):
    contenido = App._a_contenido(types, App.construir_contenido(PREGUNTA, OPCIONES, fragmentos))
    kw = dict(system_instruction=App.SYSTEM_PROMPT, temperature=0, response_mime_type="application/json")
    if thinking is not None:
        kw["thinking_config"] = thinking
    t = time.time()
    primero, ultimo = None, None
    try:
        for ch in client.models.generate_content_stream(
            model=MODELO, contents=contenido, config=types.GenerateContentConfig(**kw)
        ):
            if primero is None and ch.text:
                primero = time.time() - t
            ultimo = ch
        um = ultimo.usage_metadata if ultimo else None
        print(f"{nombre:28} 1er texto: {primero or 0:5.1f}s · total: {time.time() - t:5.1f}s · "
              f"entrada={getattr(um, 'prompt_token_count', '?')} "
              f"salida={getattr(um, 'candidates_token_count', '?')} "
              f"pensamiento={getattr(um, 'thoughts_token_count', '?')}")
    except Exception as e:
        print(f"{nombre:28} ERROR tras {time.time() - t:.1f}s: {str(e)[:200]}")


probar("A) con imágenes", con_img)
probar("B) sin imágenes", sin_img)
try:
    probar("C) imágenes + thinking bajo", con_img, types.ThinkingConfig(thinking_level="low"))
except Exception as e:
    print("C) no disponible en tu versión del SDK:", e)