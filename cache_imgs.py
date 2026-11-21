"""Cachés compartidas entre ejecuciones de Streamlit.

Streamlit reejecuta App.py entero en cada interacción, pero los módulos
importados se quedan en memoria, así que aquí viven las cachés.
"""
from functools import lru_cache

import pymupdf as fitz  # PyMuPDF


@lru_cache(maxsize=128)
def jpeg_pagina(ruta_pdf: str, mtime: float, pagina: int, dpi: int, lado_max: int, calidad: int) -> bytes:
    """Página (empezando en 1) -> JPEG. Usa el dpi pedido sin superar lado_max píxeles.
    'mtime' forma parte de la clave: si el PDF cambia, se vuelve a renderizar."""
    with fitz.open(ruta_pdf) as doc:
        pag = doc[pagina - 1]
        zoom = min(dpi / 72.0, lado_max / max(pag.rect.width, pag.rect.height))
        pix = pag.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csRGB, alpha=False)
        return pix.tobytes("jpg", jpg_quality=calidad)



@lru_cache(maxsize=4)
def obtener_cliente(api_key: str, espera_ms: int):
    from google import genai
    from google.genai import types

    print(f"[CLIENTE] Timeout configurado: {espera_ms} ms")
    print("[CLIENTE] Reintentos automáticos: 1")

    http = types.HttpOptions(
        timeout=espera_ms,
        retry_options=types.HttpRetryOptions(attempts=1)
    )

    cliente = genai.Client(
        api_key=api_key,
        http_options=http
    )

    return cliente
