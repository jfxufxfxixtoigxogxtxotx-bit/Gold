import os
import io
import json
import base64
import random
import asyncio
import logging
import tempfile
from urllib.parse import quote

import aiohttp
from aiohttp import web
from PIL import Image
import edge_tts
import imageio_ffmpeg
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery, BufferedInputFile,
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton,
    WebAppInfo, MenuButtonWebApp
)
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
CF_ACCOUNT_ID = os.getenv("CF_ACCOUNT_ID", "").strip()
CF_API_TOKEN = os.getenv("CF_API_TOKEN", "").strip()
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY", "").strip()
POLLINATIONS_API_KEY = os.getenv("POLLINATIONS_API_KEY", "").strip()
FAL_KEY = os.getenv("FAL_KEY", "").strip()

ADMIN_ID = int(os.getenv("ADMIN_ID", "0") or 0)
SPONSOR_CHANNEL = os.getenv("SPONSOR_CHANNEL", "").strip()
DAILY_FREE_LIMIT = int(os.getenv("DAILY_FREE_LIMIT", "15") or 15)
BASE_URL = (os.getenv("BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")

DB_PATH = "/tmp/gold_users.json"
router = Router()
user_mode = {}
user_voice = {}
user_model = {}

CHAT_MODELS = {
    "auto": ("🤖 Avto (Eng tezkor)", "auto"),
    "gemini": ("✨ Gemini 3.8 Flash", "gemini"),
    "gpt_oss": ("🧠 GPT-OSS 120B", "groq:openai/gpt-oss-120b"),
    "llama": ("🦙 Llama 3.3 70B", "groq:llama-3.3-70b-versatile"),
    "gemma4": ("💎 Gemma 4 31B", "or:google/gemma-4-31b-it:free"),
    "glm5": ("🐉 GLM 5.3", "or:z-ai/glm-5.3:free"),
    "nemotron": ("⚡ Nemotron 3 Ultra", "or:nvidia/nemotron-3-ultra:free"),
    "or_auto": ("🌐 OpenRouter Free", "or:openrouter/free"),
}

VOICES = {
    "malika": ("edge", "uz-UZ-MadinaNeural", "👩 Malika (uz)"),
    "sardor": ("edge", "uz-UZ-SardorNeural", "👨 Sardor (uz)"),
    "el_davron": ("el", "pNInz6obpgDQGcFmaJgB", "🎙 Davron (Eleven v3)"),
    "el_laylo": ("el", "21m00Tcm4TlvDq8ikWAM", "🎙 Laylo (Eleven v3)"),
    "svetlana": ("edge", "ru-RU-SvetlanaNeural", "👩 Anna (ru)"),
    "aria": ("edge", "en-US-AriaNeural", "👩 Emily (en)"),
}

def load_db():
    if os.path.exists(DB_PATH):
        try:
            with open(DB_PATH, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def save_db(db):
    try:
        with open(DB_PATH, "w") as f:
            json.dump(db, f)
    except Exception:
        pass

USERS = load_db()

def get_user(uid: int):
    k = str(uid)
    if k not in USERS:
        USERS[k] = {"bonus": 0, "used": 0, "refs": 0}
        save_db(USERS)
    return USERS[k]

def can_use(uid: int) -> bool:
    if ADMIN_ID and uid == ADMIN_ID:
        return True
    u = get_user(uid)
    return u["used"] < (DAILY_FREE_LIMIT + u["bonus"])

def mark_use(uid: int):
    u = get_user(uid)
    u["used"] += 1
    save_db(USERS)

async def check_sub(bot: Bot, uid: int) -> bool:
    if not SPONSOR_CHANNEL or (ADMIN_ID and uid == ADMIN_ID):
        return True
    try:
        m = await bot.get_chat_member(SPONSOR_CHANNEL, uid)
        return m.status in ("member", "administrator", "creator")
    except Exception:
        return True

def main_kb():
    rows = [
        [KeyboardButton(text="💬 AI Chat"), KeyboardButton(text="⚙️ Model tanlash")],
        [KeyboardButton(text="🎨 Rasm chizish"), KeyboardButton(text="🎬 Video yaratish")],
        [KeyboardButton(text="🎙 Ovoz → Matn"), KeyboardButton(text="🔊 Matn → Ovoz")],
        [KeyboardButton(text="👤 Profil / Referal")],
    ]
    if BASE_URL:
        rows.append([KeyboardButton(text="📱 GOLD AI Mini App", web_app=WebAppInfo(url=BASE_URL))])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def models_kb():
    btns = []
    items = list(CHAT_MODELS.items())
    for i in range(0, len(items), 2):
        row = [InlineKeyboardButton(text=items[i][1][0], callback_data=f"m:{items[i][0]}")]
        if i + 1 < len(items):
            row.append(InlineKeyboardButton(text=items[i+1][1][0], callback_data=f"m:{items[i+1][0]}"))
        btns.append(row)
    return InlineKeyboardMarkup(inline_keyboard=btns)

def voices_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👩 Malika (uz)", callback_data="v:malika"), InlineKeyboardButton(text="👨 Sardor (uz)", callback_data="v:sardor")],
        [InlineKeyboardButton(text="🎙 Davron (Eleven v3)", callback_data="v:el_davron"), InlineKeyboardButton(text="🎙 Laylo (Eleven v3)", callback_data="v:el_laylo")],
        [InlineKeyboardButton(text="👩 Anna (ru)", callback_data="v:svetlana"), InlineKeyboardButton(text="👩 Emily (en)", callback_data="v:aria")],
    ])

async def call_gemini(session, prompt, system):
    if not GEMINI_API_KEY:
        return None
    for model in ["gemini-3.5-flash-lite", "gemini-helium", "gemini-3.8-flash", "gemini-flash-latest"]:
        try:
            async with session.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
                json={"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"parts": [{"text": prompt}]}]},
                timeout=25,
            ) as r:
                if r.status == 200:
                    d = await r.json()
                    return d["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception:
            pass
    return None

async def call_groq(session, prompt, system, model="openai/gpt-oss-120b"):
    if not GROQ_API_KEY:
        return None
    try:
        async with session.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]},
            timeout=25,
        ) as r:
            if r.status == 200:
                d = await r.json()
                return d["choices"][0]["message"]["content"].strip()
    except Exception:
        pass
    return None

async def call_openrouter(session, prompt, system, model="openrouter/free"):
    if not OPENROUTER_API_KEY:
        return None
    for m in ([model, "openrouter/free"] if model != "openrouter/free" else ["openrouter/free"]):
        try:
            async with session.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json", "HTTP-Referer": "https://gold-ai.uz", "X-Title": "GOLD AI"},
                json={"model": m, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]},
                timeout=30,
            ) as r:
                if r.status == 200:
                    d = await r.json()
                    return d["choices"][0]["message"]["content"].strip()
        except Exception:
            pass
    return None

async def ask_ai(prompt: str, model_key: str = "auto", system: str = "Sen GOLD AI nomli o'zbekcha sun'iy intellekt yordamchisisiz. Qisqa, aniq va foydali javob ber.") -> str:
    spec = CHAT_MODELS.get(model_key, ("", "auto"))[1]
    async with aiohttp.ClientSession() as session:
        if spec == "gemini":
            res = await call_gemini(session, prompt, system)
            if res: return res
        elif spec.startswith("groq:"):
            res = await call_groq(session, prompt, system, spec.split(":", 1)[1])
            if res: return res
        elif spec.startswith("or:"):
            res = await call_openrouter(session, prompt, system, spec.split(":", 1)[1])
            if res: return res

        for fn in [
            lambda: call_gemini(session, prompt, system),
            lambda: call_groq(session, prompt, system, "openai/gpt-oss-120b"),
            lambda: call_openrouter(session, prompt, system, "openrouter/free"),
        ]:
            res = await fn()
            if res: return res
    return "Hozircha AI server band, birozdan so'ng urinib ko'ring."

async def transcribe_audio(audio_bytes: bytes, filename: str = "voice.ogg") -> str:
    if not GROQ_API_KEY:
        return "GROQ_API_KEY kiritilmagan."
    form = aiohttp.FormData()
    form.add_field("file", audio_bytes, filename=filename)
    form.add_field("model", "whisper-large-v3-turbo")
    async with aiohttp.ClientSession() as session:
        async with session.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            data=form,
            timeout=45,
        ) as r:
            if r.status == 200:
                return (await r.json()).get("text", "").strip() or "Ovoz aniqlanmadi."
    return "Ovozni o'qishda xatolik."

async def make_tts(text: str, vkey: str = "malika") -> bytes:
    clean = text[:1000].strip()
    if clean and clean[-1] not in ".!?":
        clean += "."
    provider, code, _ = VOICES.get(vkey, VOICES["malika"])
    if provider == "el" and ELEVENLABS_API_KEY:
        for mid in ["eleven_v3", "eleven_flash_v2_5"]:
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post(
                        f"https://api.elevenlabs.io/v1/text-to-speech/{code}",
                        headers={"xi-api-key": ELEVENLABS_API_KEY, "Content-Type": "application/json"},
                        json={"text": clean[:500], "model_id": mid},
                        timeout=30,
                    ) as r:
                        if r.status == 200:
                            return await r.read()
                        logging.warning(f"EL {mid} status {r.status}: {await r.text()}")
            except Exception as e:
                logging.warning(f"ElevenLabs err: {e}")
        code = "uz-UZ-SardorNeural" if "davron" in vkey else "uz-UZ-MadinaNeural"

    comm = edge_tts.Communicate(clean, code)
    out = bytearray()
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            out.extend(chunk["data"])
    return bytes(out)

def crop_bottom_watermark(img_bytes: bytes, pixels: int = 40) -> bytes:
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        if im.height > pixels + 100:
            im = im.crop((0, 0, im.width, im.height - pixels))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=92)
        return buf.getvalue()
    except Exception:
        return img_bytes

async def make_image(prompt: str) -> bytes | None:
    en_prompt = await ask_ai(
        f"Convert into a vivid photorealistic 8K English image prompt (lighting, reflections, cinematic, max 40 words, ONLY prompt): {prompt}",
        "auto",
        "Output only the English image prompt."
    )
    if not en_prompt or "band" in en_prompt.lower():
        en_prompt = prompt

    seed = random.randint(1, 999999)
    async with aiohttp.ClientSession() as session:
        if CF_ACCOUNT_ID and CF_API_TOKEN:
            try:
                async with session.post(
                    f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/@cf/black-forest-labs/flux-1-schnell",
                    headers={"Authorization": f"Bearer {CF_API_TOKEN}", "Content-Type": "application/json"},
                    json={"prompt": en_prompt, "steps": 6},
                    timeout=35,
                ) as r:
                    if r.status == 200:
                        if "image" in r.headers.get("Content-Type", ""):
                            return await r.read()
                        d = await r.json()
                        b64 = d.get("result", {}).get("image")
                        if b64:
                            return base64.b64decode(b64)
                    else:
                        logging.warning(f"CF status {r.status}: {await r.text()}")
            except Exception as e:
                logging.warning(f"CF err: {e}")

        if POLLINATIONS_API_KEY:
            for m in ["flux", "zimage"]:
                try:
                    async with session.get(
                        f"https://gen.pollinations.ai/image/{quote(en_prompt)}?model={m}&width=1024&height=1024&nologo=true&seed={seed}",
                        headers={"Authorization": f"Bearer {POLLINATIONS_API_KEY}"},
                        timeout=35,
                    ) as r:
                        if r.status == 200 and "image" in r.headers.get("Content-Type", ""):
                            data = await r.read()
                            if len(data) > 5000:
                                return data
                except Exception:
                    pass

        try:
            async with session.post(
                "https://aihorde.net/api/v2/generate/async",
                headers={"apikey": "0000000000", "Content-Type": "application/json"},
                json={"prompt": en_prompt, "params": {"n": 1, "width": 512, "height": 512, "steps": 20}},
                timeout=12,
            ) as r:
                if r.status in (200, 202):
                    jid = (await r.json()).get("id")
                    for _ in range(7):
                        await asyncio.sleep(3)
                        async with session.get(f"https://aihorde.net/api/v2/generate/status/{jid}", timeout=10) as st:
                            sd = await st.json()
                            if sd.get("done") and sd.get("generations"):
                                async with session.get(sd["generations"][0]["img"], timeout=15) as ir:
                                    if ir.status == 200:
                                        return await ir.read()
        except Exception:
            pass

        try:
            url = f"https://image.pollinations.ai/prompt/{quote(en_prompt)}?width=768&height=810&nologo=true&seed={seed}"
            async with session.get(url, timeout=35) as r:
                if r.status == 200 and "image" in r.headers.get("Content-Type", ""):
                    data = await r.read()
                    if len(data) > 5000:
                        return crop_bottom_watermark(data, 42)
        except Exception as e:
            logging.warning(f"Pollinations fallback err: {e}")
    return None

async def make_video(topic: str) -> tuple[bytes | None, str]:
    if FAL_KEY:
        try:
            en = await ask_ai(f"Translate to short cinematic English video prompt (max 25 words): {topic}", "auto", "Output only English prompt.")
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    "https://queue.fal.run/fal-ai/wan/v2.1/text-to-video",
                    headers={"Authorization": f"Key {FAL_KEY}", "Content-Type": "application/json"},
                    json={"prompt": en},
                    timeout=30,
                ) as r:
                    if r.status == 200:
                        req_id = (await r.json()).get("request_id")
                        for _ in range(30):
                            await asyncio.sleep(4)
                            async with session.get(f"https://queue.fal.run/fal-ai/wan/v2.1/text-to-video/requests/{req_id}", headers={"Authorization": f"Key {FAL_KEY}"}, timeout=15) as st:
                                sd = await st.json()
                                vurl = sd.get("video", {}).get("url")
                                if vurl:
                                    async with session.get(vurl, timeout=40) as vr:
                                        if vr.status == 200:
                                            return await vr.read(), "🤖 AI Video (Wan 2.1)"
        except Exception as e:
            logging.warning(f"Fal video err: {e}")

    script = await ask_ai(
        f"Shu mavzuda 2 jumlali qisqa va ta'sirli o'zbekcha video matni yoz (faqat oddiy matn, belgilarsiz, 22 so'zgacha): {topic}",
        "auto",
        "Sen qisqa Reels matni yozuvchisisan."
    )
    img = await make_image(topic)
    if not img:
        return None, ""
    audio = await make_tts(script, "sardor")
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory() as td:
        img_p, aud_p, out_p = f"{td}/img.jpg", f"{td}/aud.mp3", f"{td}/out.mp4"
        with open(img_p, "wb") as f: f.write(img)
        with open(aud_p, "wb") as f: f.write(audio)
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-y", "-i", img_p, "-i", aud_p,
            "-vf", "scale=640:640:force_original_aspect_ratio=increase,crop=640:640,zoompan=z='min(zoom+0.0012,1.18)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=300:s=540x540:fps=15",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-shortest", out_p,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        await proc.communicate()
        if os.path.exists(out_p):
            with open(out_p, "rb") as f:
                return f.read(), f"🎬 <b>Ovozli Slayd Video:</b>\n<i>{script}</i>"
    return None, ""

@router.message(CommandStart())
async def cmd_start(msg: Message):
    uid = msg.from_user.id
    parts = msg.text.split()
    is_new = str(uid) not in USERS
    get_user(uid)
    if is_new and len(parts) > 1 and parts[1].isdigit():
        ref_id = parts[1]
        if ref_id != str(uid) and ref_id in USERS:
            USERS[ref_id]["bonus"] += 10
            USERS[ref_id]["refs"] += 1
            save_db(USERS)
            try:
                await msg.bot.send_message(int(ref_id), "🎉 Do‘stingiz botga kirdi! Sizga <b>+10 ta bepul urinish</b> qo‘shildi!")
            except Exception:
                pass

    user_mode[uid] = "chat"
    await msg.answer(
        f"✨ <b>GOLD AI PRO</b> ga xush kelibsiz, {msg.from_user.first_name}!\n\n"
        "💬 <b>10+ AI Model</b> (Gemini, GPT-OSS, Gemma 4, GLM 5.3)\n"
        "🎨 <b>HD Rasm</b> (logotipsiz, bepul!)\n"
        "🎬 <b>Video Studiya</b> (Harakatli Ovozli Slayd)\n"
        "🔊 <b>Ovoz (TTS)</b> — Malika, Sardor + Eleven v3\n"
        "🎙 <b>Ovoz → Matn</b> — ovozni matnga o‘girish\n",
        reply_markup=main_kb(),
    )
    if BASE_URL:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📱 GOLD AI Mini App ni ochish", web_app=WebAppInfo(url=BASE_URL))]])
        await msg.answer("👇 Ilova ko‘rinishida ishlatish:", reply_markup=kb)

@router.message(Command("reklama"))
async def cmd_ads(msg: Message):
    if not ADMIN_ID or msg.from_user.id != ADMIN_ID:
        return
    txt = msg.text.replace("/reklama", "", 1).strip()
    if not txt:
        return await msg.answer("Foydalanish: <code>/reklama Reklama matni</code>")
    ok = 0
    for k in list(USERS.keys()):
        try:
            await msg.bot.send_message(int(k), txt)
            ok += 1
            await asyncio.sleep(0.05)
        except Exception:
            pass
    await msg.answer(f"✅ Reklama <b>{ok}</b> ta odamga yuborildi!")

@router.message(F.voice | F.audio)
async def handle_voice(msg: Message, bot: Bot):
    uid = msg.from_user.id
    if not await check_sub(bot, uid):
        return await msg.answer(f"🔒 Botdan tekin foydalanish uchun kanalga a’zo bo‘ling: {SPONSOR_CHANNEL}")
    if not can_use(uid):
        return await msg.answer("⏳ Bepul limitingiz tugadi! <b>👤 Profil / Referal</b> orqali do‘st chaqirib +10 limit oling.")
    mark_use(uid)
    wait = await msg.answer("🎙 Ovoz tinglanmoqda...")
    fobj = msg.voice or msg.audio
    buf = io.BytesIO()
    await bot.download(fobj, destination=buf)
    txt = await transcribe_audio(buf.getvalue(), f"audio.{'ogg' if msg.voice else 'mp3'}")
    await wait.edit_text(f"📝 <b>Matn:</b>\n\n{txt}")

@router.callback_query(F.data.startswith("m:"))
async def pick_model(cb: CallbackQuery):
    k = cb.data.split(":", 1)[1]
    if k in CHAT_MODELS:
        user_model[cb.from_user.id] = k
        user_mode[cb.from_user.id] = "chat"
        await cb.message.edit_text(f"✅ Model tanlandi: <b>{CHAT_MODELS[k][0]}</b>\nEndi savolingizni yozing:")
    await cb.answer()

@router.callback_query(F.data.startswith("v:"))
async def pick_voice(cb: CallbackQuery):
    k = cb.data.split(":", 1)[1]
    if k in VOICES:
        user_voice[cb.from_user.id] = k
        user_mode[cb.from_user.id] = "tts"
        await cb.message.edit_text(f"✅ Ovoz tanlandi: <b>{VOICES[k][2]}</b>\nMatningizni yuboring:")
    await cb.answer()

@router.message(F.text)
async def handle_text(msg: Message, bot: Bot):
    uid = msg.from_user.id
    text = msg.text.strip()

    if text == "💬 AI Chat":
        user_mode[uid] = "chat"
        return await msg.answer("💬 Chat rejimi yoqildi. Savolingizni yozing:")
    if text == "⚙️ Model tanlash":
        return await msg.answer("⚙️ Chat uchun AI modelni tanlang:", reply_markup=models_kb())
    if text == "🎨 Rasm chizish":
        user_mode[uid] = "image"
        return await msg.answer("🎨 Qanday rasm chizay? Tasvirlab yozing:")
    if text == "🎬 Video yaratish":
        user_mode[uid] = "video"
        return await msg.answer("🎬 Video mavzusini yozing (masalan: <i>Yer yuzini aylanayotgan it</i>):")
    if text == "🎙 Ovoz → Matn":
        return await msg.answer("🎙 Botga ovozli xabar (golos) yuboring — darhol matnga o‘giraman!")
    if text == "🔊 Matn → Ovoz":
        user_mode[uid] = "tts"
        return await msg.answer("🔊 Ovozni tanlang:", reply_markup=voices_kb())
    if text == "👤 Profil / Referal":
        u = get_user(uid)
        rem = "Cheksiz (Admin)" if (ADMIN_ID and uid == ADMIN_ID) else max(0, DAILY_FREE_LIMIT + u["bonus"] - u["used"])
        uname = (await bot.me()).username
        return await msg.answer(
            f"👤 <b>GOLD AI Profil</b>\n\n"
            f"🆔 ID: <code>{uid}</code>\n"
            f"⚡ Qolgan limit: <b>{rem}</b>\n"
            f"👥 Taklif qilingan do‘stlar: <b>{u['refs']}</b>\n\n"
            f"🎁 <b>Har bir do‘stingiz uchun +10 bepul limit!</b>\n"
            f"🔗 Sizning link: <code>https://t.me/{uname}?start={uid}</code>"
        )

    if not await check_sub(bot, uid):
        return await msg.answer(f"🔒 Botdan tekin foydalanish uchun kanalga a’zo bo‘ling: {SPONSOR_CHANNEL}")
    if not can_use(uid):
        return await msg.answer("⏳ Bepul limitingiz tugadi! <b>👤 Profil / Referal</b> ga kirib do‘st chaqiring (+10 limit).")

    mark_use(uid)
    mode = user_mode.get(uid, "chat")
    low = text.lower()
    if mode == "chat" and any(w in low for w in ["rasm chiz", "rasmini chiz", "rasm yarat", "rasmini yarat"]):
        mode = "image"

    if mode == "image":
        wait = await msg.answer("🎨 Logotipsiz HD rasm chizilmoqda...")
        img = await make_image(text)
        await wait.delete()
        if img:
            await msg.answer_photo(BufferedInputFile(img, "gold_ai.jpg"), caption=f"✨ <b>GOLD AI:</b> {text}")
        else:
            await msg.answer("❌ Rasm serveri band, birozdan keyin urinib ko‘ring.")
        return

    if mode == "video":
        wait = await msg.answer("🎬 Video tayyorlanmoqda (15-30 soniya)...")
        vid, cap = await make_video(text)
        await wait.delete()
        if vid:
            await msg.answer_video(BufferedInputFile(vid, "gold_video.mp4"), caption=cap)
        else:
            await msg.answer("❌ Video tayyorlab bo‘lmadi, qayta urinib ko‘ring.")
        return

    if mode == "tts":
        wait = await msg.answer("🔊 Ovoz yozilmoqda...")
        audio = await make_tts(text, user_voice.get(uid, "malika"))
        await wait.delete()
        await msg.answer_audio(BufferedInputFile(audio, "gold_voice.mp3"), caption="✨ <b>GOLD AI Ovoz</b>")
        return

    wait = await msg.answer("⏳...")
    ans = await ask_ai(text, user_model.get(uid, "auto"))
    await wait.edit_text(ans, parse_mode=None)

async def web_index(request): return web.FileResponse("index.html")
async def web_health(request): return web.Response(text="OK")

async def api_chat(request):
    d = await request.json()
    p = d.get("prompt", "").strip()
    m = d.get("model", "auto")
    if not p: return web.json_response({"error": "Matn yozing"}, status=400)
    return web.json_response({"reply": await ask_ai(p, m)})

async def api_image(request):
    d = await request.json()
    p = d.get("prompt", "").strip()
    if not p: return web.json_response({"error": "Prompt yozing"}, status=400)
    img = await make_image(p)
    if not img: return web.json_response({"error": "Server band"}, status=503)
    return web.Response(body=img, content_type="image/jpeg")

async def api_video(request):
    d = await request.json()
    p = d.get("prompt", "").strip()
    if not p: return web.json_response({"error": "Mavzu yozing"}, status=400)
    vid, _ = await make_video(p)
    if not vid: return web.json_response({"error": "Video tayyorlab bo'lmadi"}, status=503)
    return web.Response(body=vid, content_type="video/mp4")

async def api_tts(request):
    d = await request.json()
    t = d.get("text", "").strip()
    v = d.get("voice", "malika")
    if not t: return web.json_response({"error": "Matn yozing"}, status=400)
    return web.Response(body=await make_tts(t, v), content_type="audio/mpeg")

async def api_stt(request):
    reader = await request.multipart()
    field = await reader.next()
    if not field: return web.json_response({"error": "Audio topilmadi"}, status=400)
    return web.json_response({"text": await transcribe_audio(await field.read(), field.filename or "voice.webm")})

async def on_startup(bot: Bot):
    if BASE_URL:
        try:
            await bot.set_webhook(f"{BASE_URL}/webhook", drop_pending_updates=True)
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="GOLD AI", web_app=WebAppInfo(url=BASE_URL)))
        except Exception as e:
            logging.error(f"Startup err: {e}")

def main():
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    dp.startup.register(on_startup)

    app = web.Application(client_max_size=25 * 1024 * 1024)
    app.router.add_get("/", web_index)
    app.router.add_get("/health", web_health)
    app.router.add_post("/api/chat", api_chat)
    app.router.add_post("/api/image", api_image)
    app.router.add_post("/api/video", api_video)
    app.router.add_post("/api/tts", api_tts)
    app.router.add_post("/api/stt", api_stt)

    SimpleRequestHandler(dispatcher=dp, bot=bot).register(app, path="/webhook")
    setup_application(app, dp, bot=bot)
    web.run_app(app, host="0.0.0.0", port=int(os.getenv("PORT", 10000)))

if __name__ == "__main__":
    main() 
