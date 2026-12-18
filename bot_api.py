import aiohttp
from .config import BASE_URLS


class BotAPI:
    def __init__(self, platform, token):
        self.platform = platform
        self.token = token
        self.base = f"{BASE_URLS[platform]}/bot{token}"
        self.file_base = f"{BASE_URLS[platform]}/file/bot{token}"
        self.session = None

    async def start(self):
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90))

    async def close(self):
        if self.session:
            await self.session.close()

    async def call(self, method, data=None):
        async with self.session.post(f"{self.base}/{method}", json=data or {}) as response:
            result = await response.json()
            if not result.get("ok", True):
                raise RuntimeError(str(result))
            return result.get("result")

    async def send_text(self, chat_id, text, markup=None):
        data = {"chat_id": chat_id, "text": text}
        if markup:
            data["reply_markup"] = markup
        return await self.call("sendMessage", data)

    async def send_voice(self, chat_id, path, caption=None):
        form = aiohttp.FormData()
        form.add_field("chat_id", str(chat_id))
        if caption:
            form.add_field("caption", caption[:1000])
        with open(path, "rb") as audio:
            form.add_field("voice", audio, filename="debate.ogg", content_type="audio/ogg")
            async with self.session.post(f"{self.base}/sendVoice", data=form) as response:
                result = await response.json()
        if not result.get("ok", True):
            raise RuntimeError(str(result))
        return result.get("result")

    async def download_file(self, file_id, destination):
        info = await self.call("getFile", {"file_id": file_id})
        path = info["file_path"]
        async with self.session.get(f"{self.file_base}/{path}") as response:
            response.raise_for_status()
            data = await response.read()
        with open(destination, "wb") as output:
            output.write(data)
        return destination

    async def answer_callback(self, callback_id, text=""):
        return await self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})

    async def send_voice_id(self, chat_id, file_id, caption=None):
        data = {"chat_id": chat_id, "voice": file_id}
        if caption:
            data["caption"] = caption[:1000]
        return await self.call("sendVoice", data)

    async def delete_message(self, chat_id, message_id):
        return await self.call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})
