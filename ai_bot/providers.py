"""Клиенты Groq / Gemini / NVIDIA без сторонних SDK (только aiohttp) + цепочки с запасными вариантами."""
import base64
import re

import aiohttp

import config
from keypool import pool

GROQ = "https://api.groq.com/openai/v1"
NVIDIA = "https://integrate.api.nvidia.com/v1"
GEMINI = "https://generativelanguage.googleapis.com/v1beta"
_session = None


class ProviderError(Exception):
    def __init__(self, status, msg=""):
        super().__init__(f"{status}: {msg}"[:300])
        self.status = status


async def session():
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120))
    return _session


async def close():
    if _session and not _session.closed:
        await _session.close()


async def _post(url, headers, *, json=None, data=None):
    """Единая точка HTTP (в тестах подменяется). Возвращает (status, parsed_json, headers)."""
    s = await session()
    async with s.post(url, headers=headers, json=json, data=data) as r:
        try:
            body = await r.json(content_type=None)
        except Exception:
            body = {"error": (await r.text())[:200]}
        return r.status, body, dict(r.headers)


def _err_text(body):
    if isinstance(body, dict):
        e = body.get("error")
        if isinstance(e, dict):
            return str(e.get("message") or e)[:200]
        return str(e or body)[:200]
    return str(body)[:200]


async def _with_key(provider, call):
    """Пробует ключи провайдера по очереди; 429/5xx/401 переводят на следующий ключ."""
    p = pool(provider)
    if not p.keys:
        raise ProviderError(0, f"нет ключей {provider}")
    last = ProviderError(429, "все ключи на паузе")
    for _ in range(max(1, len(p.keys))):
        key = p.pick()
        if key is None:
            break
        status, body, headers = await call(key)
        if status == 200:
            return body
        ra = None
        try:
            ra = float(headers.get("retry-after", "")) if headers.get("retry-after") else None
        except ValueError:
            pass
        p.penalize(key, status, ra)
        last = ProviderError(status, _err_text(body))
        if status in (400, 404):        # ошибка запроса/модели — другой ключ не поможет
            break
    raise last


# ---------- текст / зрение ----------

def _openai_messages(messages, system, media):
    out = [{"role": "system", "content": system}] if system else []
    for i, (role, text) in enumerate(messages):
        if media and i == len(messages) - 1 and role == "user":
            parts = [{"type": "text", "text": text}]
            for mime, raw in media:
                if mime.startswith("image/"):
                    parts.append({"type": "image_url",
                                  "image_url": {"url": f"data:{mime};base64,{base64.b64encode(raw).decode()}"}})
            out.append({"role": role, "content": parts})
        else:
            out.append({"role": role, "content": text})
    return out


async def chat_openai(provider, model, messages, system=None, media=None, max_tokens=2048):
    base = GROQ if provider == "groq" else NVIDIA
    payload = {"model": model, "messages": _openai_messages(messages, system, media),
               "max_tokens": max_tokens, "temperature": 0.7}

    async def call(key):
        return await _post(f"{base}/chat/completions", {"Authorization": f"Bearer {key}"}, json=payload)

    body = await _with_key(provider, call)
    try:
        text = body["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise ProviderError(502, "пустой ответ")
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


async def chat_gemini(model, messages, system=None, media=None, max_tokens=2048):
    contents = []
    for i, (role, text) in enumerate(messages):
        parts = [{"text": text}]
        if media and i == len(messages) - 1 and role == "user":
            for mime, raw in media:
                parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(raw).decode()}})
        contents.append({"role": "user" if role == "user" else "model", "parts": parts})
    payload = {"contents": contents, "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.7}}
    if system:
        payload["system_instruction"] = {"parts": [{"text": system}]}

    async def call(key):
        return await _post(f"{GEMINI}/models/{model}:generateContent",
                           {"x-goog-api-key": key, "Content-Type": "application/json"}, json=payload)

    body = await _with_key("gemini", call)
    try:
        parts = body["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip()
    except (KeyError, IndexError, TypeError):
        raise ProviderError(502, "Gemini: пустой ответ (возможно, фильтр безопасности)")


async def run_chain(steps, messages, system=None, media=None, max_tokens=2048):
    """steps: [(provider, model), ...]. Возвращает (text, 'provider/model'). Пропускает недоступные шаги."""
    last = ProviderError(0, "нет доступных моделей")
    for provider, model in steps:
        if not model or not pool(provider).keys:
            continue
        try:
            if provider == "gemini":
                text = await chat_gemini(model, messages, system, media, max_tokens)
            else:
                text = await chat_openai(provider, model, messages, system, media, max_tokens)
            if text:
                return text, f"{provider}/{model}"
        except ProviderError as e:
            last = e
    raise last


# ---------- голос ----------

async def transcribe(raw, filename="voice.ogg", mime="audio/ogg", language=None):
    """Whisper на Groq; если не вышло — Gemini по аудио."""
    err = None
    if pool("groq").keys:
        async def call(key):
            form = aiohttp.FormData()
            form.add_field("file", raw, filename=filename, content_type=mime)
            form.add_field("model", config.GROQ_WHISPER)
            form.add_field("response_format", "json")
            if language:
                form.add_field("language", language)
            return await _post(f"{GROQ}/audio/transcriptions", {"Authorization": f"Bearer {key}"}, data=form)
        try:
            body = await _with_key("groq", call)
            return (body.get("text") or "").strip()
        except ProviderError as e:
            err = e
    if pool("gemini").keys:
        try:
            return await chat_gemini(config.GEMINI_LITE, [("user", "Transcribe this audio exactly, in its original language. Output only the text.")],
                                     media=[(mime, raw)], max_tokens=4096)
        except ProviderError as e:
            err = e
    raise err or ProviderError(0, "нет ключей для распознавания речи")


# ---------- картинки ----------

async def gen_image(prompt):
    """Gemini-картинки (нужен платный ключ), затем NVIDIA (Flux). Возвращает (bytes, 'provider/model')."""
    last = ProviderError(0, "нет ключей для генерации картинок")
    if pool("gemini").keys and config.GEMINI_IMAGE:
        payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                   "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}}

        async def call(key):
            return await _post(f"{GEMINI}/models/{config.GEMINI_IMAGE}:generateContent",
                               {"x-goog-api-key": key, "Content-Type": "application/json"}, json=payload)
        try:
            body = await _with_key("gemini", call)
            for part in body["candidates"][0]["content"]["parts"]:
                d = part.get("inlineData") or part.get("inline_data")
                if d and d.get("data"):
                    return base64.b64decode(d["data"]), f"gemini/{config.GEMINI_IMAGE}"
            last = ProviderError(502, "Gemini не вернул картинку")
        except (ProviderError, KeyError, IndexError, TypeError) as e:
            last = e if isinstance(e, ProviderError) else ProviderError(502, "ответ Gemini без картинки")
    if pool("nvidia").keys and config.NVIDIA_IMAGE:
        payload = {"prompt": prompt, "width": 1024, "height": 1024, "seed": 0, "steps": 4}

        async def call2(key):
            return await _post(f"https://ai.api.nvidia.com/v1/genai/{config.NVIDIA_IMAGE}",
                               {"Authorization": f"Bearer {key}", "Accept": "application/json"}, json=payload)
        try:
            body = await _with_key("nvidia", call2)
            art = (body.get("artifacts") or [{}])[0]
            b64 = art.get("base64") or (body.get("image") or "")
            if b64:
                return base64.b64decode(b64), f"nvidia/{config.NVIDIA_IMAGE}"
            last = ProviderError(502, "NVIDIA не вернул картинку")
        except ProviderError as e:
            last = e
    raise last


async def ping(provider):
    """Проверка каждого ключа (для /keys): минимальный запрос."""
    res = []
    for key in list(pool(provider).keys):
        if provider == "gemini":
            st, body, _ = await _post(f"{GEMINI}/models/{config.GEMINI_LITE}:generateContent",
                                      {"x-goog-api-key": key},
                                      json={"contents": [{"parts": [{"text": "hi"}]}],
                                            "generationConfig": {"maxOutputTokens": 4}})
        else:
            base, model = (GROQ, config.GROQ_FAST) if provider == "groq" else (NVIDIA, config.NVIDIA_TEXT)
            st, body, _ = await _post(f"{base}/chat/completions", {"Authorization": f"Bearer {key}"},
                                      json={"model": model, "messages": [{"role": "user", "content": "hi"}],
                                            "max_tokens": 4})
        res.append((st, _err_text(body) if st != 200 else "ok"))
    return res
