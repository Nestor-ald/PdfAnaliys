
import os
import statistics
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

# Rutas del proyecto
AQUI = Path(__file__).resolve().parent
PROYECTO = AQUI.parent if (AQUI.parent / "App.py").exists() else AQUI

sys.path.insert(0, str(PROYECTO))

# Cargar variables ANTES de importar App
load_dotenv(PROYECTO / ".env", override=True)

import App

RUTA = r"Z:\Pfleger_Basis_Kurs\Modul6\Grundkenntnisse psychiatrischer Erkrankungen I.pdf"

PREGUNTA = "Welche der nachfolgenden Fakten über Depressionen sind richtig (mehrere Antworten sind richtig)?"

OPCIONES = [
    "Depressionen treten bei Menschen aller sozialen Schichten in westlichen Nationen auf",
    "Während ca. 25 % erwachsener Frauen an einer Depression erkranken, sind nur ca. 10 % aller erwachsenen Männer betroffen.",
    "Nur etwa 25% aller Depressionen wird erkannt",
    "Nicht nur Erwachsene leiden an Depressionen: ca. 2 % Kinder unter 12 Jahren und 5 % Jugendliche unter 20 Jahren erkranken an Depressionen.",
    "Eine affektive Störung mit krankhaft niedergedrückter Stimmung des Kranken, die mit einer Vielzahl psychischer, psychosozialer und körperlicher Symptome einhergehen kann.",
    "In Deutschland erkranken ca. 0,2 % aller Bundesbürger einmal in ihrem Leben an einer Depression"
]

MODELOS = [
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-3.5-flash",
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-4-carbon",
    "gemini-3.5-trabscribe"
    "gemini-flash-lite-latest"


]

RONDAS = 5
TIMEOUT_S = 40

api_key = os.getenv("GEMINI_API_KEY")
if not api_key:
    raise RuntimeError("Falta GEMINI_API_KEY en el archivo .env")

client = genai.Client(
    api_key=api_key,
    http_options=types.HttpOptions(
        timeout=TIMEOUT_S * 1000,
        retry_options=types.HttpRetryOptions(attempts=1)
    )
)

# Preparar el documento una sola vez para todos los modelos
paginas, _ = App.cargar_pdfs(RUTA, False)
frag, _ = App.seleccionar_fragmentos(
    paginas,
    PREGUNTA,
    OPCIONES,
    int(os.getenv("MAX_CHARS", "60000"))
)
frag = App.preparar_imagenes(frag, {})

contenido = App._a_contenido(
    types,
    App.construir_contenido(PREGUNTA, OPCIONES, frag)
)

config = types.GenerateContentConfig(
    system_instruction=App.SYSTEM_PROMPT,
    temperature=0,
    response_mime_type="application/json"
)

res = {m: [] for m in MODELOS}

for ronda in range(1, RONDAS + 1):
    print(f"\n--- Ronda {ronda}/{RONDAS} ---")

    # Rotar el orden para reducir el sesgo por orden de ejecución
    desplazamiento = (ronda - 1) % len(MODELOS)
    orden = MODELOS[desplazamiento:] + MODELOS[:desplazamiento]

    for m in orden:
        inicio = time.perf_counter()

        try:
            respuesta = client.models.generate_content(
                model=m,
                contents=contenido,
                config=config
            )

            segundos = time.perf_counter() - inicio

            try:
                out = App.validar_y_calcular(
                    App.extraer_json(respuesta.text or ""),
                    OPCIONES
                )

                detalle = f"posiciones={out['posiciones']}"
                res[m].append((True, segundos, detalle))

                print(f"{m:32} OK      {segundos:6.1f}s  {detalle}")

            except Exception as e:
                res[m].append((False, segundos, "JSON inválido"))
                print(f"{m:32} JSON?   {segundos:6.1f}s  {type(e).__name__}: {str(e)[:100]}")

        except Exception as e:
            segundos = time.perf_counter() - inicio
            detalle = f"{type(e).__name__}: {str(e)[:100]}"
            res[m].append((False, segundos, detalle))

            print(f"{m:32} ERROR   {segundos:6.1f}s  {detalle}")

print("\n=== RESUMEN ===")

filas = []

for m, resultados in res.items():
    oks = [s for ok, s, _ in resultados if ok]

    filas.append((
        -len(oks),
        statistics.median(oks) if oks else 999,
        m,
        len(oks),
        max(oks) if oks else 0
    ))

for _, mediana, modelo, exitos, peor in sorted(filas):
    texto = (
        f"mediana {mediana:5.1f}s · peor {peor:5.1f}s"
        if exitos else "sin respuestas válidas"
    )

    print(f"{modelo:32} {exitos}/{RONDAS} válidas · {texto}")
