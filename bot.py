import os
import io
import random
import asyncio
import logging
from urllib.parse import quote

import aiohttp
from aiohttp import web
import edge_tts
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
POLLINATIONS_API_KEY = os.getenv("POLLINATIONS_API_KEY", "").strip()
BASE_URL = (os.getenv("BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")

router = Router()
user_mode = {}
user_voice = {}
user_count = {}

VOICES = {
    "madina": ("uz-UZ-MadinaNeural", "👩 Madina (O'zbek)"),
    "sardor": ("uz-UZ-SardorNeural", "👨 Sardor (O'zbek)"),
    "svetlana": ("ru-RU-SvetlanaNeural", "👩 Svetlana (Rus)"),
    "aria": ("en-US-AriaNeural", "👩 Aria (Ingliz)"),
}

def main_kb():
    rows = [
        [KeyboardButton(text="💬 AI Chat"), KeyboardButton(text="🎨 Rasm yaratish")],
        [KeyboardButton(text="🎙 Ovoz → Matn"), KeyboardButton(text="🔊 Matn → Ovoz")],
        [KeyboardButton(text="👤 Profil")],
    ]
    if BASE_URL:
        rows.append([KeyboardButton(text="📱 GOLD AI Mini App", web_app=WebAppInfo(url=BASE_URL))])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def voices_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="👩 Madina (UZ)", callback_data="v:madina"),
            InlineKeyboardButton(text="👨 Sardor (UZ)", callback_data="v:sardor"),
        ],
        [
            InlineKeyboardButton(text="👩 Svetlana (RU)", callback_data="v:svetlana"),
            InlineKeyboardButton(text="👩 Aria (EN)", callback_data="v:aria"),
        ]
    ])

async def ask_ai(prompt: str, system: str = "Sen GOLD AI nomli foydali o'zbekcha sun'iy intellekt yordamchisisiz. Aniq, tushunarli va samimiy javob ber.") -> str:
    async with aiohttp.ClientSession() as session:
        if GEMINI_API_KEY:
            for model in ["gemini-3.5-flash-lite", "gemini-helium", "gemini-3.8-flash", "gemini-flash-latest"]:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                headers = {"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"}
                payload = {
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"parts": [{"text": prompt}]}],
                }
                try:
                    async with session.post(url, headers=headers, json=payload, timeout=30) as r:
                        if r.status == 200:
                            data = await r.json()
                            txt = data["candidates"][0]["content"]["parts"][0]["text"]
                            if txt:
                                return txt.strip()
                except Exception as e:
                    logging.warning(f"Gemini {model} err: {e}")

        if GROQ_API_KEY:
            for model in ["openai/gpt-oss-120b", "llama-3.3-70b-versatile"]:
                try:
                    async with session.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
                        json={
                            "model": model,
                            "messages": [
                                {"role": "system", "content": system},
                                {"role": "user", "content": prompt},
                            ],
                        },
                        timeout=30,
                    ) as r:
                        if r.status == 200:
                            data = await r.json()
                            return data["choices"][0]["message"]["content"].strip()
                except Exception as e:
                    logging.warning(f"Groq {model} err: {e}")
    return "Hozircha AI server band, birozdan so'ng qayta urinib ko'ring."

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
                data = await r.json()
                return data.get("text", "").strip() or "Ovoz aniqlanmadi."
            err = await r.text()
            logging.error(f"STT err: {err}")
            return "Ovozni o'qishda xatolik yuz berdi."

async def make_tts(text: str, voice_code: str = "uz-UZ-MadinaNeural") -> bytes:
    comm = edge_tts.Communicate(text[:1000], voice_code)
    out = bytearray()
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            out.extend(chunk["data"])
    return bytes(out)

async def make_image(prompt: str) -> bytes | None:
    en_prompt = await ask_ai(
        f"Convert this user request into a vivid, ultra-detailed photorealistic 8K English image prompt (describe lighting, camera angle, reflections, textures, cinematic mood, max 45 words, output ONLY the prompt): {prompt}",
        system="You are an expert AI image prompt engineer. Output only the English prompt, nothing else."
    )
    if not en_prompt or "band" in en_prompt.lower():
        en_prompt = prompt

    seed = random.randint(1, 999999)
    async with aiohttp.ClientSession() as session:
        if POLLINATIONS_API_KEY:
            for model in ["flux", "zimage"]:
                try:
                    url = f"https://gen.pollinations.ai/image/{quote(en_prompt)}?model={model}&width=1024&height=1024&nologo=true&seed={seed}"
                    headers = {"Authorization": f"Bearer {POLLINATIONS_API_KEY}"}
                    async with session.get(url, headers=headers, timeout=45) as r:
                        if r.status == 200 and "image" in r.headers.get("Content-Type", ""):
                            data = await r.read()
                            if len(data) > 5000:
                                return data
                except Exception as e:
                    logging.warning(f"GenPollinations {model} err: {e}")

        for payload in [
            {"prompt": en_prompt, "models": ["AlbedoBase XL (SDXL)", "Juggernaut XL", "Flux.1-Schnell fp8 (Compact)"], "params": {"n": 1, "width": 768, "height": 768, "steps": 24}},
            {"prompt": en_prompt, "params": {"n": 1, "width": 512, "height": 512, "steps": 22}},
        ]:
            try:
                async with session.post(
                    "https://aihorde.net/api/v2/generate/async",
                    headers={"apikey": "0000000000", "Content-Type": "application/json"},
                    json=payload,
                    timeout=20,
                ) as r:
                    if r.status in (200, 202):
                        job = await r.json()
                        job_id = job.get("id")
                        for _ in range(18):
                            await asyncio.sleep(3)
                            async with session.get(f"https://aihorde.net/api/v2/generate/status/{job_id}", timeout=15) as st:
                                sdata = await st.json()
                                if sdata.get("done") and sdata.get("generations"):
                                    img_url = sdata["generations"][0]["img"]
                                    async with session.get(img_url, timeout=20) as ir:
                                        if ir.status == 200:
                                            return await ir.read()
            except Exception as e:
                logging.warning(f"AI Horde err: {e}")

        try:
            url = f"https://image.pollinations.ai/prompt/{quote(en_prompt)}?width=768&height=768&nologo=true&seed={seed}"
            async with session.get(url, timeout=35) as r:
                if r.status == 200 and "image" in r.headers.get("Content-Type", ""):
                    data = await r.read()
                    if len(data) > 5000:
                        return data
        except Exception as e:
            logging.warning(f"Pollinations fallback err: {e}")
    return None

@router.message(CommandStart())
async def cmd_start(msg: Message):
    user_mode[msg.from_user.id] = "chat"
    inline = None
    if BASE_URL:
        inline = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📱 GOLD AI Mini App ni ochish", web_app=WebAppInfo(url=BASE_URL))
        ]])
    await msg.answer(
        f"✨ <b>GOLD AI</b> ga xush kelibsiz, {msg.from_user.first_name}!\n\n"
        "Bu botda 4 ta kuchli funksiya <b>mutlaqo bepul</b>:\n"
        "1️⃣ 💬 <b>AI Chat</b> — istalgan savolga javob\n"
        "2️⃣ 🎨 <b>Rasm chizish</b> — matndan rasm yaratish\n"
        "3️⃣ 🎙 <b>Ovoz → Matn</b> — ovozli xabarni matnga o‘girish\n"
        "4️⃣ 🔊 <b>Matn → Ovoz</b> — o‘zbekcha ovozda o‘qib berish\n\n"
        "👇 Pastdagi tugmalardan birini tanlang yoki to‘g‘ridan-to‘g‘ri yozing!",
        reply_markup=main_kb(),
    )
    if inline:
        await msg.answer("🔥 Rasmdagidek ilova (Mini App) ko‘rinishida ishlatish uchun:", reply_markup=inline)

@router.message(F.voice | F.audio)
async def handle_voice(msg: Message, bot: Bot):
    uid = msg.from_user.id
    user_count[uid] = user_count.get(uid, 0) + 1
    wait = await msg.answer("🎙 Ovoz tinglanmoqda...")
    file_obj = msg.voice or msg.audio
    buf = io.BytesIO()
    await bot.download(file_obj, destination=buf)
    ext = "ogg" if msg.voice else "mp3"
    txt = await transcribe_audio(buf.getvalue(), f"audio.{ext}")
    await wait.edit_text(f"📝 <b>Matn:</b>\n\n{txt}")

@router.callback_query(F.data.startswith("v:"))
async def pick_voice(cb: CallbackQuery):
    key = cb.data.split(":")[1]
    if key in VOICES:
        user_voice[cb.from_user.id] = VOICES[key][0]
        user_mode[cb.from_user.id] = "tts"
        await cb.message.edit_text(f"✅ Tanlandi: <b>{VOICES[key][1]}</b>\nEndi ovozga aylantirmoqchi bo‘lgan matningizni yuboring:")
    await cb.answer()

@router.message(Command("rasm"))
async def cmd_rasm(msg: Message):
    prompt = msg.text.replace("/rasm", "", 1).strip()
    if not prompt:
        user_mode[msg.from_user.id] = "image"
        return await msg.answer("🎨 Qanday rasm chizib beray? Tasvirlab yozing:")
    wait = await msg.answer("🎨 Rasm chizilmoqda (10-30 soniya)...")
    img = await make_image(prompt)
    await wait.delete()
    if img:
        await msg.answer_photo(BufferedInputFile(img, "gold_ai.jpg"), caption=f"✨ <b>GOLD AI:</b> {prompt}")
    else:
        await msg.answer("❌ Rasm yaratish serveri band, birozdan so‘ng urinib ko‘ring.")

@router.message(F.text)
async def handle_text(msg: Message):
    uid = msg.from_user.id
    text = msg.text.strip()

    if text == "💬 AI Chat":
        user_mode[uid] = "chat"
        return await msg.answer("💬 Chat rejimi yoqildi. Savolingizni yozing:")
    if text == "🎨 Rasm yaratish":
        user_mode[uid] = "image"
        return await msg.answer("🎨 Qanday rasm yaratay? Tasvirlab yozing (masalan: <i>Toshkent ko'chalarida tilla rangli mashina</i>):")
    if text == "🎙 Ovoz → Matn":
        return await msg.answer("🎙 Shunchaki botga <b>ovozli xabar (golos)</b> yoki audio yuboring — darhol matnga o‘girib beraman!")
    if text == "🔊 Matn → Ovoz":
        user_mode[uid] = "tts"
        return await msg.answer("🔊 Avval ovozni tanlang, keyin matn yuboring:", reply_markup=voices_kb())
    if text == "👤 Profil":
        cnt = user_count.get(uid, 0)
        return await msg.answer(
            f"👤 <b>Sizning profilingiz</b>\n\n"
            f"🆔 ID: <code>{uid}</code>\n"
            f"📊 Foydalanishlar: <b>{cnt}</b> marta\n"
            f"💎 Tarif: <b>GOLD BEPUL</b>\n"
            f"🔗 Do‘stingizni chaqiring: <code>https://t.me/{(await msg.bot.me()).username}?start={uid}</code>"
        )

    user_count[uid] = user_count.get(uid, 0) + 1
    mode = user_mode.get(uid, "chat")

    if mode == "image":
        wait = await msg.answer("🎨 Rasm chizilmoqda (10-30 soniya)...")
        img = await make_image(text)
        await wait.delete()
        if img:
            await msg.answer_photo(BufferedInputFile(img, "gold_ai.jpg"), caption=f"✨ <b>GOLD AI:</b> {text}")
        else:
            await msg.answer("❌ Hozir rasm serveri band, birozdan keyin urinib ko‘ring.")
        return

    if mode == "tts":
        wait = await msg.answer("🔊 Ovoz yozilmoqda...")
        vcode = user_voice.get(uid, "uz-UZ-MadinaNeural")
        audio = await make_tts(text, vcode)
        await wait.delete()
        await msg.answer_audio(BufferedInputFile(audio, "gold_voice.mp3"), caption="✨ <b>GOLD AI Ovoz</b>")
        return

    wait = await msg.answer("⏳...")
    ans = await ask_ai(text)
    await wait.edit_text(ans, parse_mode=None)

async def web_index(request):
    return web.FileResponse("index.html")

async def web_health(request):
    return web.Response(text="OK")

async def api_chat(request):
    data = await request.json()
    prompt = data.get("prompt", "").strip()
    if not prompt:
        return web.json_response({"error": "Matn yozing"}, status=400)
    reply = await ask_ai(prompt)
    return web.json_response({"reply": reply})

async def api_image(request):
    data = await request.json()
    prompt = data.get("prompt", "").strip()
    if not prompt:
        return web.json_response({"error": "Prompt yozing"}, status=400)
    img = await make_image(prompt)
    if not img:
        return web.json_response({"error": "Rasm yaratib bo'lmadi, qayta urining"}, status=503)
    return web.Response(body=img, content_type="image/jpeg")

async def api_tts(request):
    data = await request.json()
    text = data.get("text", "").strip()
    vkey = data.get("voice", "madina")
    vcode = VOICES.get(vkey, VOICES["madina"])[0]
    if not text:
        return web.json_response({"error": "Matn yozing"}, status=400)
    audio = await make_tts(text, vcode)
    return web.Response(body=audio, content_type="audio/mpeg")

async def api_stt(request):
    reader = await request.multipart()
    field = await reader.next()
    if not field:
        return web.json_response({"error": "Audio topilmadi"}, status=400)
    audio_bytes = await field.read()
    fname = field.filename or "voice.webm"
    text = await transcribe_audio(audio_bytes, fname)
    return web.json_response({"text": text})

async def on_startup(bot: Bot):
    if BASE_URL:
        try:
            await bot.set_webhook(f"{BASE_URL}/webhook", drop_pending_updates=True)
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="GOLD AI", web_app=WebAppInfo(url=BASE_URL))
            )
            logging.info(f"Webhook & Mini App set to {BASE_URL}")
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
    app.router.add_post("/api/tts", api_tts)
    app.router.add_post("/api/stt", api_stt)

    SimpleRequestHandler(dispatcher=dp, bot=bot).register(app, path="/webhook")
    setup_application(app, dp, bot=bot)
    port = int(os.getenv("PORT", 10000))
    web.run_app(app, host="0.0.0.0", port=port)

if __name__ == "__main__":
    main()
