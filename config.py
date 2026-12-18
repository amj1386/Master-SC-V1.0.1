import os
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
BALE_TOKEN = os.getenv("BALE_TOKEN", "").strip()
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
SPEECH_SECONDS = int(os.getenv("SPEECH_SECONDS", "240"))
DEBATE_GAP_SECONDS = int(os.getenv("DEBATE_GAP_SECONDS", "60"))
DATABASE_PATH = os.getenv("DATABASE_PATH", "storage/arash.db")
ADMIN_IDS = {
    "telegram": {x.strip() for x in os.getenv("ADMIN_IDS_TELEGRAM", "").split(",") if x.strip()},
    "bale": {x.strip() for x in os.getenv("ADMIN_IDS_BALE", "").split(",") if x.strip()},
}
TOKENS = {"telegram": TELEGRAM_TOKEN, "bale": BALE_TOKEN}
BASE_URLS = {"telegram": "https://api.telegram.org", "bale": "https://tapi.bale.ai"}
