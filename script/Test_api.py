import os
import time
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()
client = genai.Client(
    api_key=os.getenv("GEMINI_API_KEY"),
    http_options=types.HttpOptions(timeout=30000, retry_options=types.HttpRetryOptions(attempts=1)),
)

print("Modelos disponibles con generateContent:")
for mod in client.models.list():
    if "generateContent" in (mod.supported_actions or []):
        print("  ", mod.name)

for m in ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.1-flash-lite"):
    t = time.time()
    try:
        r = client.models.generate_content(model=m, contents="Responde solo: ok")
        print(m, "-> OK", f"{time.time() - t:.1f}s", r.text.strip())
    except Exception as e:
        print(m, "-> ERROR", f"{time.time() - t:.1f}s", str(e)[:250])