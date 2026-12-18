import asyncio
import os
import aiohttp
from faster_whisper import WhisperModel
from .config import OLLAMA_URL, OLLAMA_MODEL, WHISPER_MODEL, WHISPER_DEVICE, WHISPER_COMPUTE_TYPE

_model = None
_model_lock = asyncio.Lock()


def transcribe_sync(path):
    global _model
    if _model is None:
        _model = WhisperModel(WHISPER_MODEL, device=WHISPER_DEVICE, compute_type=WHISPER_COMPUTE_TYPE)
    segments, info = _model.transcribe(path, language="fa", beam_size=3, vad_filter=True)
    return " ".join(segment.text.strip() for segment in segments).strip()


async def transcribe(path):
    async with _model_lock:
        return await asyncio.to_thread(transcribe_sync, path)


async def ask_ai(prompt):
    timeout = aiohttp.ClientTimeout(total=240)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(f"{OLLAMA_URL}/api/generate", json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False}) as response:
            response.raise_for_status()
            data = await response.json()
            return data.get("response", "").strip()


async def analyze_judge_voice(path, debate_id, judge_label):
    transcript = await transcribe(path)
    if not transcript:
        return "", "صدای داور به متن قابل اتکایی تبدیل نشد."
    prompt = f"""تو دستیار تحلیل آموزشی مناظره هستی. متن زیر گفتار داور شماره {judge_label} درباره مناظره شماره {debate_id} است. فقط بر اساس همین متن تحلیل کن و چیزی را جعل نکن. اگر داور درباره تیم یا فرد مشخصی حرف زده، همان را مشخص کن. خروجی فارسی و کوتاه با بخش‌های موضوع نظر، نکات مثبت، نقدها، پیشنهادها و میزان اطمینان باشد. اگر اطلاعات کافی نیست صریح بگو. متن: {transcript}"""
    try:
        analysis = await ask_ai(prompt)
    except Exception:
        analysis = "تحلیل خودکار در دسترس نبود؛ متن پیاده‌سازی‌شده برای بررسی انسانی ذخیره شد."
    return transcript, analysis


async def build_report_ai(context):
    prompt = """گزارش نهایی فارسی برای یک مناظره دانشگاهی تهیه کن. فقط از داده‌های ارائه‌شده استفاده کن. میانگین‌ها و رتبه‌ها را تغییر نده. تحلیل AI را از امتیاز رسمی داوران جدا نگه دار. اگر داده‌ای ناقص است آن را اعلام کن. گزارش مختصر، منظم و بی‌طرف باشد.\n\n""" + context
    try:
        return await ask_ai(prompt)
    except Exception:
        return context
