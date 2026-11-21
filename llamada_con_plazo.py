"""Llamada a Gemini con plazo duro.

El timeout del SDK no cortó llamadas de 173-188 s aunque estaba configurado a 37 s.
Aquí la llamada se ejecuta en un hilo y se espera como máximo `plazo_s` segundos:
si el modelo no responde a tiempo, se abandona y la app pasa al siguiente modelo.
(El hilo abandonado termina solo cuando el SDK devuelva o falle; su resultado se ignora.)
"""
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as _EsperaAgotada

# Margen amplio: un hilo abandonado puede seguir ocupado hasta ~3 min.
_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="gemini")


class PlazoAgotado(TimeoutError):
    """El modelo no respondió dentro del plazo."""


def generar_con_plazo(client, plazo_s: float, **kwargs):
    """Equivale a client.models.generate_content(**kwargs), pero lanza PlazoAgotado
    si no hay respuesta en `plazo_s` segundos."""
    futuro = _POOL.submit(client.models.generate_content, **kwargs)
    try:
        return futuro.result(timeout=plazo_s)
    except _EsperaAgotada:
        if futuro.done():  # el TimeoutError venía de dentro de la llamada, no de nuestra espera
            raise
        futuro.cancel()
        raise PlazoAgotado(f"sin respuesta en {plazo_s:g} s")