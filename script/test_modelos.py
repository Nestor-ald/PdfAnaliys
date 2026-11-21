import os
import statistics
import time

from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv(override=True)

MODELOS = [
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gema-a-31b-it",
    "gema-4-26b-a4b-it",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
]
RONDAS = 3          # veces que se prueba cada modelo
TIMEOUT_S = 20      # si tarda más, cuenta como fallo

client = genai.Client(
    api_key=os.getenv("GEMINI_API_KEY"),
    http_options=types.HttpOptions(timeout=TIMEOUT_S * 1000, retry_options=types.HttpRetryOptions(attempts=1)),
)

resultados = {m: [] for m in MODELOS}  # lista de (ok, segundos, error)

for ronda in range(1, RONDAS + 1):
    print(f"--- Ronda {ronda}/{RONDAS} ---")
    for m in MODELOS:
        t = time.time()
        try:
            client.models.generate_content(model=m, contents="Responde solo: ok")
            seg = time.time() - t
            resultados[m].append((True, seg, ""))
            print(f"{m:28} OK     {seg:5.1f}s")
        except Exception as e:
            seg = time.time() - t
            resultados[m].append((False, seg, str(e)[:60]))
            print(f"{m:28} ERROR  {seg:5.1f}s  {str(e)[:60]}")

print("\n=== RESUMEN (ordenado por fiabilidad y velocidad) ===")
filas = []
for m, r in resultados.items():
    oks = [s for ok, s, _ in r if ok]
    filas.append((-len(oks), statistics.median(oks) if oks else 999, m, len(oks), max(oks) if oks else 0))
for _, med, m, n_ok, peor in sorted(filas):
    estado = f"mediana {med:4.1f}s · peor {peor:4.1f}s" if n_ok else "sin respuestas"
    print(f"{m:28} {n_ok}/{RONDAS} OK · {estado}")