import asyncio
import hashlib
import os
import secrets
import time
from pathlib import Path
from .config import TOKENS, ADMIN_IDS, SPEECH_SECONDS, DEBATE_GAP_SECONDS
from .database import initialize, connect, one, all_rows, execute
from .bot_api import BotAPI
from .ai_engine import analyze_judge_voice, transcribe
from .reporting import format_report

ROOT = Path(__file__).resolve().parent.parent
MEDIA = ROOT / "media"
MEDIA.mkdir(exist_ok=True)
STEPS = [
    (1, "تیم اول", "Prime Minister", "معرفی موضوع، تعریف مسئله، اعلام موضع و ارائه استدلالهای اصلی"),
    (2, "تیم دوم", "Leader of Opposition", "مخالفت با موضع موافق، نقد استدلالها و ارائه دلایل مخالفت"),
    (3, "تیم اول", "Deputy Prime Minister", "پاسخ به استدلالهای مخالف و تقویت موضع موافق"),
    (4, "تیم دوم", "Deputy Leader of Opposition", "پاسخ به استدلالهای موافق و توسعه موضع مخالف"),
    (5, "تیم سوم", "Member of Government", "ارائه یک استدلال یا زاویه تحلیلی جدید در حمایت از موضوع"),
    (6, "تیم چهارم", "Member of Opposition", "ارائه زاویه تحلیلی جدید در مخالفت با موضوع"),
    (7, "تیم سوم", "Government Whip", "جمع‌بندی استدلالهای موافق و توضیح برتری آنها"),
    (8, "تیم چهارم", "Opposition Whip", "جمع‌بندی استدلالهای مخالف و دفاع نهایی از موضع تیم"),
]
CRITERIA_LIMITS = [30, 25, 15, 10, 10, 10]


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 240000).hex()
    return f"{salt}${digest}"


def password_ok(password, stored):
    salt, digest = stored.split("$", 1)
    return secrets.compare_digest(password_hash(password, salt).split("$", 1)[1], digest)


def get_user(platform, chat_id):
    return one("SELECT * FROM users WHERE platform=? AND chat_id=? AND active=1", (platform, str(chat_id)))


def is_admin(platform, chat_id):
    return str(chat_id) in ADMIN_IDS[platform]


def debate_assignment(debate_id, user_id):
    return one("SELECT * FROM assignments WHERE debate_id=? AND user_id=?", (debate_id, user_id))


def next_speaker(debate_id, step):
    info = STEPS[step - 1]
    return one("SELECT u.*,a.team,a.role_name FROM assignments a JOIN users u ON u.id=a.user_id WHERE a.debate_id=? AND a.team=? AND a.role_name=?", (debate_id, int(info[0] == 0), info[2]))


class Application:
    def __init__(self):
        self.bots = {}
        self.offsets = {"telegram": 0, "bale": 0}
        self.background = set()

    async def send(self, platform, chat_id, text, markup=None):
        await self.bots[platform].send_text(chat_id, text, markup)

    async def announce_step(self, debate_id, platform=None):
        debate = one("SELECT * FROM debates WHERE id=?", (debate_id,))
        if not debate or debate["current_step"] > 8:
            return
        step = debate["current_step"]
        number, team_label, role_name, task = STEPS[step - 1]
        team = int(team_label.split()[-1])
        speaker = one("SELECT u.* FROM assignments a JOIN users u ON u.id=a.user_id WHERE a.debate_id=? AND a.team=? AND a.role_name=?", (debate_id, team, role_name))
        if not speaker:
            await self.notify_debate(debate_id, f"سخنران نوبت {step} برای {role_name} تعیین نشده است. مدیر باید ابتدا تخصیص را کامل کند.")
            return
        await self.notify_debate(debate_id, f"مناظره شماره {debate_id}\nنوبت {step} از ۸\nتیم: {team}\nنقش: {role_name}\nسخنران: {speaker['display_name']}\nوظیفه: {task}\nمدت مجاز: ۴ دقیقه\nسخنران اکنون ویس خود را ارسال کند.")

    async def notify_debate(self, debate_id, message):
        recipients = all_rows("SELECT DISTINCT u.platform,u.chat_id FROM users u JOIN assignments a ON a.user_id=u.id WHERE a.debate_id=? AND u.chat_id IS NOT NULL AND u.active=1", (debate_id,))
        await asyncio.gather(*(self.send(row["platform"], row["chat_id"], message) for row in recipients), return_exceptions=True)

    async def broadcast_voice(self, platform, file_id, path, caption, debate_id):
        recipients = all_rows("SELECT DISTINCT u.platform,u.chat_id FROM users u JOIN assignments a ON a.user_id=u.id WHERE a.debate_id=? AND u.chat_id IS NOT NULL AND u.active=1", (debate_id,))
        tasks = []
        for row in recipients:
            target = row["platform"]
            if target == platform:
                tasks.append(self.bots[target].send_voice_id(row["chat_id"], file_id, caption))
            else:
                tasks.append(self.bots[target].send_voice(row["chat_id"], path, caption))
        await asyncio.gather(*tasks, return_exceptions=True)

    async def start_debate(self, debate_id):
        debate = one("SELECT * FROM debates WHERE id=?", (debate_id,))
        if not debate or debate["status"] != "draft":
            raise ValueError("مناظره وجود ندارد یا قبلاً شروع شده است")
        for step in STEPS:
            team = int(step[1].split()[-1])
            found = one("SELECT 1 FROM assignments a JOIN users u ON u.id=a.user_id WHERE a.debate_id=? AND a.team=? AND a.role_name=?", (debate_id, team, step[2]))
            if not found:
                raise ValueError(f"سخنران {step[2]} برای تیم {team} ثبت نشده است")
        judge_count = one("SELECT COUNT(*) AS n FROM assignments a JOIN users u ON u.id=a.user_id WHERE a.debate_id=? AND u.role='judge'", (debate_id,))["n"]
        if judge_count != 5:
            raise ValueError(f"برای شروع دقیقاً پنج داور لازم است؛ اکنون {judge_count} داور تخصیص یافته‌اند")
        gray_groups = {row["gray_group"] for row in all_rows("SELECT DISTINCT u.gray_group FROM assignments a JOIN users u ON u.id=a.user_id WHERE a.debate_id=? AND u.role='gray'", (debate_id,))}
        if gray_groups != {1, 2, 3, 4}:
            raise ValueError("برای شروع باید دست‌کم یک عضو از هر چهار گروه خاکستری تخصیص داده شود")
        execute("UPDATE debates SET status='live',current_step=1 WHERE id=?", (debate_id,))
        await self.notify_debate(debate_id, f"مناظره شماره {debate_id} آغاز شد. موضوع: {debate['topic']}\nارسال ویس فقط برای سخنران نوبت فعال امکان‌پذیر است.")
        await self.announce_step(debate_id)

    async def finish_debate(self, debate_id):
        execute("UPDATE debates SET status='review',current_step=9 WHERE id=?", (debate_id,))
        await self.notify_debate(debate_id, f"هشت سخنرانی مناظره شماره {debate_id} پایان یافت. داوران امتیازها و ویس جمع‌بندی را ثبت کنند. گروه‌های خاکستری نیز گزارش صوتی خود را ارسال کنند. پس از پنج دقیقه نظرسنجی آغاز می‌شود.")
        await asyncio.sleep(300)
        await self.start_polls(debate_id)

    async def start_polls(self, debate_id):
        gray_users = all_rows("SELECT u.platform,u.chat_id FROM users u JOIN assignments a ON a.user_id=u.id WHERE a.debate_id=? AND u.role='gray' AND u.chat_id IS NOT NULL", (debate_id,))
        teams = [[{"text": f"تیم {team}", "callback_data": f"vote:{debate_id}:team:{team}"}] for team in range(1, 5)]
        speakers = all_rows("SELECT u.id,u.display_name FROM users u JOIN assignments a ON a.user_id=u.id WHERE a.debate_id=? AND a.role_name IS NOT NULL ORDER BY a.team,a.role_name", (debate_id,))
        buttons = [[{"text": row["display_name"][:30], "callback_data": f"vote:{debate_id}:speaker:{row['id']}"}] for row in speakers]
        for row in gray_users:
            await self.send(row["platform"], row["chat_id"], "نظرسنجی اول: بهترین گروه مناظره کدام بود؟", {"inline_keyboard": teams})
            await self.send(row["platform"], row["chat_id"], "نظرسنجی دوم: بهترین مناظره‌کننده چه کسی بود؟", {"inline_keyboard": buttons})
        await self.notify_debate(debate_id, "نظرسنجی گروه‌های خاکستری در پیام خصوصی برای اعضای این گروه‌ها ارسال شد.")

    async def publish_report(self, debate_id):
        score_counts = all_rows("SELECT team,COUNT(*) AS n FROM scores WHERE debate_id=? GROUP BY team", (debate_id,))
        score_map = {row["team"]: row["n"] for row in score_counts}
        if any(score_map.get(team, 0) != 5 for team in range(1, 5)):
            raise ValueError("گزارش نهایی نیازمند ثبت امتیاز هر پنج داور برای هر چهار تیم است.")
        review_count = one("SELECT COUNT(DISTINCT judge_id) AS n FROM judge_reviews WHERE debate_id=? AND transcript<>'' AND analysis<>''", (debate_id,))["n"]
        if review_count != 5:
            raise ValueError("گزارش نهایی تا پایان تبدیل و تحلیل ویس هر پنج داور آماده نمی‌شود.")
        gray_groups = {row["gray_group"] for row in all_rows("SELECT DISTINCT u.gray_group FROM gray_reviews g JOIN users u ON u.id=g.user_id WHERE g.debate_id=? AND g.transcript<>''", (debate_id,))}
        if gray_groups != {1, 2, 3, 4}:
            raise ValueError("برای گزارش نهایی باید گزارش صوتی هر چهار گروه خاکستری ثبت و تبدیل شود.")
        expected_voters = one("SELECT COUNT(*) AS n FROM assignments a JOIN users u ON u.id=a.user_id WHERE a.debate_id=? AND u.role='gray'", (debate_id,))["n"]
        for vote_type in ("team", "speaker"):
            actual = one("SELECT COUNT(*) AS n FROM votes WHERE debate_id=? AND vote_type=?", (debate_id, vote_type))["n"]
            if actual < expected_voters:
                raise ValueError("گزارش نهایی پس از تکمیل هر دو رأی تمام اعضای گروه‌های خاکستری قابل انتشار است.")
        final = format_report(debate_id)
        execute("INSERT OR REPLACE INTO reports(debate_id,body) VALUES(?,?)", (debate_id, final))
        recipients = all_rows("SELECT DISTINCT u.platform,u.chat_id FROM users u JOIN assignments a ON a.user_id=u.id WHERE a.debate_id=? AND u.chat_id IS NOT NULL", (debate_id,))
        chunks = []
        remaining = final
        while remaining:
            cut = min(3900, len(remaining))
            if cut < len(remaining):
                newline = remaining.rfind("\n", 0, cut)
                if newline > 1000:
                    cut = newline
            chunks.append(remaining[:cut])
            remaining = remaining[cut:].lstrip()
        for row in recipients:
            for index, chunk in enumerate(chunks, 1):
                await self.send(row["platform"], row["chat_id"], f"بخش {index}/{len(chunks)}\n{chunk}")

    async def handle_voice(self, platform, message, user):
        voice = message.get("voice") or message.get("audio")
        if not voice:
            return
        duration = int(voice.get("duration", 0))
        file_id = voice["file_id"]
        if user["role"] == "speaker":
            debate = one("SELECT d.* FROM debates d JOIN assignments a ON a.debate_id=d.id WHERE a.user_id=? AND d.status='live' ORDER BY d.id DESC LIMIT 1", (user["id"],))
            if not debate:
                await self.send(platform, message["chat"]["id"], "در حال حاضر مناظره فعالی برای شما وجود ندارد.")
                return
            step = debate["current_step"]
            if not 1 <= step <= 8:
                return
            number, team_label, role_name, task = STEPS[step - 1]
            team = int(team_label.split()[-1])
            assigned = one("SELECT 1 FROM assignments WHERE debate_id=? AND user_id=? AND team=? AND role_name=?", (debate["id"], user["id"], team, role_name))
            if not assigned:
                await self.send(platform, message["chat"]["id"], "نوبت فعلی متعلق به شما نیست.")
                return
            if duration > SPEECH_SECONDS:
                await self.send(platform, message["chat"]["id"], "مدت ویس بیشتر از چهار دقیقه است. لطفاً ویس کوتاه‌تر ارسال کنید.")
                return
            path = str(MEDIA / f"debate_{debate['id']}_speech_{step}_{int(time.time())}.ogg")
            await self.bots[platform].download_file(file_id, path)
            execute("INSERT INTO speeches(debate_id,step,user_id,platform,file_id,file_path,duration) VALUES(?,?,?,?,?,?,?)", (debate["id"], step, user["id"], platform, file_id, path, duration))
            caption = f"مناظره {debate['id']} | نوبت {step} از ۸ | تیم {team} | {role_name} | {user['display_name']}"
            await self.broadcast_voice(platform, file_id, path, caption, debate["id"])
            if step == 8:
                await self.send(platform, message["chat"]["id"], "ویس نهایی دریافت و برای شرکت‌کنندگان ارسال شد. مناظره به مرحله داوری می‌رود.")
                task = asyncio.create_task(self.finish_debate(debate["id"]))
                self.background.add(task)
                task.add_done_callback(self.background.discard)
            else:
                execute("UPDATE debates SET current_step=? WHERE id=?", (step + 1, debate["id"]))
                await self.notify_debate(debate["id"], f"نوبت {step} ثبت شد. نوبت بعدی آماده ارسال است.")
                await asyncio.sleep(DEBATE_GAP_SECONDS)
                await self.announce_step(debate["id"])
            return
        if user["role"] == "judge":
            debate = one("SELECT d.* FROM debates d JOIN assignments a ON a.debate_id=d.id WHERE a.user_id=? AND d.status='review' ORDER BY d.id DESC LIMIT 1", (user["id"],))
            if not debate:
                await self.send(platform, message["chat"]["id"], "در حال حاضر مرحله دریافت جمع‌بندی داور فعال نیست.")
                return
            path = str(MEDIA / f"judge_{debate['id']}_{user['id']}_{int(time.time())}.ogg")
            await self.bots[platform].download_file(file_id, path)
            execute("INSERT INTO judge_reviews(debate_id,judge_id,file_path) VALUES(?,?,?)", (debate["id"], user["id"], path))
            await self.broadcast_voice(platform, file_id, path, f"مناظره {debate['id']} | جمع‌بندی داور", debate["id"])
            judge_ids = all_rows("SELECT u.id FROM users u JOIN assignments a ON a.user_id=u.id WHERE a.debate_id=? AND u.role='judge' ORDER BY u.id", (debate["id"],))
            label = next((index for index, row in enumerate(judge_ids, 1) if row["id"] == user["id"]), 1)
            async def process():
                transcript, analysis = await analyze_judge_voice(path, debate["id"], label)
                execute("UPDATE judge_reviews SET transcript=?,analysis=? WHERE debate_id=? AND judge_id=? AND file_path=?", (transcript, analysis, debate["id"], user["id"], path))
            task = asyncio.create_task(process())
            self.background.add(task)
            task.add_done_callback(self.background.discard)
            await self.send(platform, message["chat"]["id"], "ویس جمع‌بندی دریافت شد و در پس‌زمینه تحلیل می‌شود.")
            return
        if user["role"] == "gray":
            debate = one("SELECT d.* FROM debates d JOIN assignments a ON a.debate_id=d.id WHERE a.user_id=? AND d.status='review' ORDER BY d.id DESC LIMIT 1", (user["id"],))
            if not debate:
                await self.send(platform, message["chat"]["id"], "در حال حاضر زمان ثبت گزارش گروه خاکستری نیست.")
                return
            if duration > 45:
                await self.send(platform, message["chat"]["id"], "گزارش نماینده گروه خاکستری حداکثر ۴۵ ثانیه است. لطفاً ویس کوتاه‌تری ارسال کنید.")
                return
            path = str(MEDIA / f"gray_{debate['id']}_{user['id']}_{int(time.time())}.ogg")
            await self.bots[platform].download_file(file_id, path)
            execute("INSERT OR REPLACE INTO gray_reviews(debate_id,user_id,file_path) VALUES(?,?,?)", (debate["id"], user["id"], path))
            await self.broadcast_voice(platform, file_id, path, f"مناظره {debate['id']} | گزارش گروه خاکستری", debate["id"])
            async def process_gray():
                transcript = await transcribe(path)
                execute("UPDATE gray_reviews SET transcript=? WHERE debate_id=? AND user_id=?", (transcript, debate["id"], user["id"]))
            task = asyncio.create_task(process_gray())
            self.background.add(task)
            task.add_done_callback(self.background.discard)
            await self.send(platform, message["chat"]["id"], "گزارش صوتی دریافت شد.")

    async def handle_callback(self, platform, update):
        callback = update["callback_query"]
        data = callback.get("data", "")
        parts = data.split(":")
        if len(parts) != 4 or parts[0] != "vote":
            return
        _, debate_id, vote_type, choice = parts
        user = get_user(platform, callback["from"]["id"])
        if not user or user["role"] != "gray":
            await self.bots[platform].answer_callback(callback["id"], "این نظرسنجی مخصوص گروه‌های خاکستری است.")
            return
        try:
            execute("INSERT INTO votes(debate_id,voter_id,vote_type,choice) VALUES(?,?,?,?)", (int(debate_id), user["id"], vote_type, choice))
            await self.bots[platform].answer_callback(callback["id"], "رأی شما ثبت شد.")
        except Exception:
            await self.bots[platform].answer_callback(callback["id"], "شما قبلاً در این بخش رأی داده‌اید.")

    async def handle_text(self, platform, message):
        chat_id = str(message["chat"]["id"])
        text = (message.get("text") or "").strip()
        parts = text.split()
        if not parts:
            return
        command = parts[0].split("@")[0]
        user = get_user(platform, chat_id)
        if command == "/myid":
            await self.send(platform, chat_id, f"شناسه عددی شما در {platform}: {message.get('from', {}).get('id', chat_id)}")
            return
        if command == "/start":
            await self.send(platform, chat_id, "به ربات ARASH Debate خوش آمدید. برای ورود از /login نام_کاربری رمز_عبور استفاده کنید. برای مشاهده شناسه عددی خود /myid را بفرستید.")
            return
        if command == "/login" and len(parts) == 3:
            record = one("SELECT * FROM users WHERE username=? AND platform=? AND active=1", (parts[1], platform))
            if not record or not password_ok(parts[2], record["password_hash"]):
                await self.send(platform, chat_id, "نام کاربری یا رمز عبور اشتباه است.")
                return
            execute("UPDATE users SET chat_id=? WHERE id=?", (chat_id, record["id"]))
            try:
                await self.bots[platform].delete_message(chat_id, message["message_id"])
            except Exception:
                pass
            await self.send(platform, chat_id, f"ورود موفق بود. نقش شما: {record['role']} | نام نمایشی: {record['display_name']}")
            return
        if command == "/help":
            await self.send(platform, chat_id, "دستورها:\n/login username password\n/adminhelp برای مدیر\n/score debate team argument rebuttal delivery structure teamwork time_rules note\n/vote team|speaker فقط از دکمه‌های نظرسنجی")
            return
        if command == "/adminhelp":
            if not is_admin(platform, chat_id):
                await self.send(platform, chat_id, "دسترسی ندارید.")
                return
            await self.send(platform, chat_id, "/register username password display_name speaker|judge|gray [gray_group]\n/create debate_id topic\n/assign debate_id username team role_name\n/startdebate debate_id\n/publish debate_id\n/close debate_id\n/addadmin: شناسه عددی مدیر را در فایل env وارد کنید")
            return
        if command == "/register":
            if not is_admin(platform, chat_id) or len(parts) not in (5, 6):
                await self.send(platform, chat_id, "فرمت: /register username password display_name speaker|judge|gray [gray_group]")
                return
            username, password, display_name, role = parts[1:5]
            if role not in {"speaker", "judge", "gray"} or len(password) < 8:
                await self.send(platform, chat_id, "نقش نامعتبر است یا رمز عبور باید حداقل ۸ نویسه باشد.")
                return
            gray_group = int(parts[5]) if len(parts) == 6 else None
            if role == "gray" and gray_group not in (1, 2, 3, 4):
                await self.send(platform, chat_id, "برای گروه خاکستری شماره گروه ۱ تا ۴ را وارد کنید.")
                return
            try:
                execute("INSERT INTO users(username,password_hash,display_name,role,gray_group,platform) VALUES(?,?,?,?,?,?)", (username, password_hash(password), display_name, role, gray_group, platform))
                try:
                    await self.bots[platform].delete_message(chat_id, message["message_id"])
                except Exception:
                    pass
                await self.send(platform, chat_id, "کاربر ثبت شد. کاربر باید ابتدا /start و سپس /login را اجرا کند.")
            except Exception:
                await self.send(platform, chat_id, "این نام کاربری قبلاً ثبت شده است.")
            return
        if command == "/create":
            if not is_admin(platform, chat_id) or len(parts) < 3:
                return
            debate_id = int(parts[1])
            topic = " ".join(parts[2:])
            try:
                execute("INSERT INTO debates(id,topic) VALUES(?,?)", (debate_id, topic))
                await self.send(platform, chat_id, f"مناظره شماره {debate_id} ایجاد شد.")
            except Exception:
                await self.send(platform, chat_id, "شماره مناظره تکراری است.")
            return
        if command == "/assign":
            if not is_admin(platform, chat_id) or len(parts) < 5:
                await self.send(platform, chat_id, "فرمت: /assign debate_id username team role_name")
                return
            debate_id, username, team, role_name = int(parts[1]), parts[2], int(parts[3]), " ".join(parts[4:])
            target = one("SELECT id,role FROM users WHERE username=? AND platform=?", (username, platform))
            if not target:
                await self.send(platform, chat_id, "کاربر پیدا نشد.")
                return
            if target["role"] == "speaker" and (team not in (1, 2, 3, 4) or role_name not in [x[2] for x in STEPS]):
                await self.send(platform, chat_id, "تیم یا نقش سخنران معتبر نیست.")
                return
            if target["role"] != "speaker":
                team = None
                role_name = None
            try:
                execute("INSERT OR REPLACE INTO assignments(debate_id,user_id,team,role_name) VALUES(?,?,?,?)", (debate_id, target["id"], team, role_name))
                await self.send(platform, chat_id, "تخصیص انجام شد.")
            except Exception as error:
                await self.send(platform, chat_id, f"خطا در تخصیص: {error}")
            return
        if command == "/startdebate" and len(parts) == 2:
            if not is_admin(platform, chat_id):
                return
            try:
                await self.start_debate(int(parts[1]))
            except Exception as error:
                await self.send(platform, chat_id, str(error))
            return
        if command == "/close" and len(parts) == 2:
            if is_admin(platform, chat_id):
                execute("UPDATE debates SET status='closed' WHERE id=?", (int(parts[1]),))
                await self.send(platform, chat_id, "مناظره بسته شد.")
            return
        if command == "/score":
            if not user or user["role"] != "judge" or len(parts) < 9:
                await self.send(platform, chat_id, "فرمت: /score debate team argument rebuttal delivery structure teamwork time_rules note")
                return
            debate_id, team = int(parts[1]), int(parts[2])
            values = [float(x) for x in parts[3:9]]
            if any(value < 0 or value > limit for value, limit in zip(values, CRITERIA_LIMITS)):
                await self.send(platform, chat_id, "امتیازها از سقف معیارها بیشتر یا منفی هستند.")
                return
            assignment = debate_assignment(debate_id, user["id"])
            debate_status = one("SELECT status FROM debates WHERE id=?", (debate_id,))
            if not debate_status or debate_status["status"] != "review":
                await self.send(platform, chat_id, "امتیازدهی فقط پس از پایان مناظره فعال می‌شود.")
                return
            if not assignment:
                await self.send(platform, chat_id, "شما برای این مناظره به‌عنوان داور ثبت نشده‌اید.")
                return
            note = " ".join(parts[9:])
            execute("INSERT OR REPLACE INTO scores(debate_id,judge_id,team,argument,rebuttal,delivery,structure,teamwork,time_rules,note) VALUES(?,?,?,?,?,?,?,?,?,?)", (debate_id, user["id"], team, *values, note))
            await self.send(platform, chat_id, "امتیاز ثبت شد.")
            return
        if command == "/publish" and len(parts) == 2:
            if not is_admin(platform, chat_id):
                return
            try:
                await self.publish_report(int(parts[1]))
                await self.send(platform, chat_id, "گزارش برای افراد ثبت‌شده در مناظره ارسال شد.")
            except Exception as error:
                await self.send(platform, chat_id, str(error))
            return
        if command == "/status":
            rows = all_rows("SELECT id,topic,status,current_step FROM debates ORDER BY id DESC LIMIT 10")
            await self.send(platform, chat_id, "\n".join(f"{r['id']} | {r['topic']} | {r['status']} | نوبت {r['current_step']}" for r in rows) or "مناظره‌ای ثبت نشده است.")
            return
        await self.send(platform, chat_id, "دستور شناخته نشد. /help")

    async def process_update(self, platform, update):
        if "callback_query" in update:
            await self.handle_callback(platform, update)
            return
        message = update.get("message") or update.get("edited_message")
        if not message:
            return
        chat_id = str(message.get("chat", {}).get("id", ""))
        user = get_user(platform, chat_id)
        if message.get("voice") or message.get("audio"):
            if user:
                await self.handle_voice(platform, message, user)
            else:
                await self.send(platform, chat_id, "ابتدا /login را اجرا کنید.")
            return
        await self.handle_text(platform, message)

    async def poll(self, platform, token):
        bot = BotAPI(platform, token)
        await bot.start()
        self.bots[platform] = bot
        while True:
            try:
                updates = await bot.call("getUpdates", {"offset": self.offsets[platform], "timeout": 25, "allowed_updates": ["message", "callback_query"]})
                for update in updates:
                    self.offsets[platform] = update["update_id"] + 1
                    try:
                        await self.process_update(platform, update)
                    except Exception as error:
                        message = update.get("message", {})
                        chat = message.get("chat", {}).get("id")
                        if chat:
                            await self.send(platform, chat, f"خطای پردازش رخ داد: {str(error)[:250]}")
            except Exception:
                await asyncio.sleep(3)

    async def run(self):
        initialize()
        tasks = [self.poll(platform, token) for platform, token in TOKENS.items() if token]
        if not tasks:
            raise RuntimeError("حداقل یکی از TELEGRAM_TOKEN یا BALE_TOKEN باید تنظیم شود")
        await asyncio.gather(*tasks)


async def main():
    await Application().run()


if __name__ == "__main__":
    asyncio.run(main())
