# Asistente de preguntas con PDF

Lee PDF de una ruta de tu ordenador y responde preguntas tipo test (única o múltiple) basándose solo en ellos.

## Instalación
```
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux/Mac: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env          # Linux/Mac: cp .env.example .env
```
Edita `.env` y pon tu `GEMINI_API_KEY`.

## Arranque
```
streamlit run app.py
```

## Uso
1. En la barra lateral escribe la ruta de una carpeta o de un PDF y pulsa **Cargar**.
2. Pega la pregunta (primera línea) y las opciones (una por línea). Mira la vista previa numerada.
3. Pulsa **Responder**. Verás las respuestas, sus posiciones y el análisis de cada opción.

El historial se guarda en `historial.json`.