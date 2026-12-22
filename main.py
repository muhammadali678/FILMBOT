import asyncio
import os
import sqlite3
import threading

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    MessageOriginChannel,
    ReplyKeyboardMarkup,
)

# ==================== SOZLAMALAR ====================
TOKEN = os.getenv("BOT_TOKEN")
OWNER = int(os.getenv("ADMIN_ID", "0"))  # Bosh admin Telegram ID
DEFAULT_TRAILER = os.getenv("TRAILER", "https://t.me/treylerlar")
DEFAULT_STORAGE_ID = os.getenv("STORAGE_CHANNEL_ID", "").strip()  # Ixtiyoriy: -100...

# ==================== MA'LUMOTLAR BAZASI ====================
db = sqlite3.connect("kino.db", check_same_thread=False)
db_lock = threading.Lock()
db.row_factory = sqlite3.Row
db.execute("PRAGMA journal_mode=WAL;")
db.executescript("""
CREATE TABLE IF NOT EXISTS kino (
    kod TEXT PRIMARY KEY,
    file_id TEXT,
    storage_chat_id INTEGER,
    storage_msg_id INTEGER,
    nom TEXT,
    info TEXT,
    korish INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    sana TEXT DEFAULT CURRENT_DATE
);
CREATE TABLE IF NOT EXISTS baho (
    user_id INTEGER,
    kod TEXT,
    ball INTEGER,
    PRIMARY KEY (user_id, kod)
);
CREATE TABLE IF NOT EXISTS saqlangan (
    user_id INTEGER,
    kod TEXT,
    PRIMARY KEY (user_id, kod)
);
CREATE TABLE IF NOT EXISTS kanal (
    nom TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS sozlamalar (
    kalit TEXT PRIMARY KEY,
    qiymat TEXT
);
""")

# Eski v3 bazasidan avtomatik migratsiya
mavjud_ustunlar = {r["name"] for r in db.execute("PRAGMA table_info(kino)").fetchall()}
if "storage_chat_id" not in mavjud_ustunlar:
    db.execute("ALTER TABLE kino ADD COLUMN storage_chat_id INTEGER")
if "storage_msg_id" not in mavjud_ustunlar:
    db.execute("ALTER TABLE kino ADD COLUMN storage_msg_id INTEGER")
db.commit()

if DEFAULT_STORAGE_ID:
    db.execute(
        "INSERT OR IGNORE INTO sozlamalar (kalit, qiymat) VALUES ('baza_kanal_id', ?)",
        (DEFAULT_STORAGE_ID,),
    )
    db.commit()

dp = Dispatcher()


def sql(q, *p):
    with db_lock, db:
        return db.execute(q, p)


def get_setting(kalit: str, default=None):
    row = sql("SELECT qiymat FROM sozlamalar WHERE kalit=?", kalit).fetchone()
    return row["qiymat"] if row else default


def set_setting(kalit: str, qiymat: str):
    sql(
        "INSERT OR REPLACE INTO sozlamalar (kalit, qiymat) VALUES (?, ?)",
        kalit,
        str(qiymat),
    )


def get_baza_id():
    val = get_setting("baza_kanal_id")
    if val:
        try:
            return int(val)
        except ValueError:
            return None
    return None


def get_trailer_url():
    return get_setting("treyler_kanal", DEFAULT_TRAILER)


def is_admin(event):
    uid = event.from_user.id
    return uid == OWNER or bool(sql("SELECT 1 FROM admins WHERE id=?", uid).fetchone())


def btn(text, data=None, url=None):
    return InlineKeyboardButton(text=text, callback_data=data, url=url)


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def reply(*rows):
    return ReplyKeyboardMarkup(
        resize_keyboard=True,
        keyboard=[[KeyboardButton(text=t) for t in r] for r in rows],
    )


MENU = reply(
    ["🔍 Qidirish", "🎲 Tasodifiy"],
    ["🔥 Top", "🆕 Yangi"],
    ["⭐ Reyting", "❤️ Saqlanganlar"],
    ["👤 Hisobim", "✍️ Adminga yozish"],
)
BEKOR = reply(["❌ Bekor qilish"])
PANEL = kb([
    [btn("🎬 Kino qo'shish", "add"), btn("✏️ Tahrirlash", "list:0")],
    [btn("🗄 Baza kanal", "baza"), btn("📢 Ochiq / Obuna kanallar", "klist")],
    [btn("➕ Obuna kanal qo'shish", "kadd"), btn("📊 Statistika", "stat")],
    [btn("📨 Xabar yuborish", "xabar"), btn("👑 Admin qo'shish", "aadd")],
    [btn("👥 Adminlar", "alist")],
])
XUSH = "Xush kelibsiz! 🎬 Film kodini yoki nomini yuboring."


class S(StatesGroup):
    video = State()
    kod = State()
    nom = State()
    info = State()
    edit = State()
    kanal = State()
    baza = State()
    admin = State()
    xabar = State()
    murojaat = State()


# ==================== MAJBURIY OBUNA MIDDLEWARE ====================
async def qolgan_kanallar(bot: Bot, uid: int):
    qolgan = []
    for k in sql("SELECT nom FROM kanal").fetchall():
        nom = k["nom"]
        try:
            a = await bot.get_chat_member(nom, uid)
            azo = a.is_member if a.status == "restricted" else a.status not in ("left", "kicked")
        except Exception as e:
            # Bot kanaldan chiqarilsa yoki kanal o'chirilsa hamma foydalanuvchini bloklamaymiz
            print(f"[OGOHLANTIRISH] {nom} tekshirilmadi (bot adminmi?):", e)
            continue
        if not azo:
            qolgan.append(nom)
    return qolgan


def extract_start_code(event) -> str:
    if isinstance(event, Message) and event.text and event.text.startswith("/start "):
        parts = event.text.split(maxsplit=1)
        if len(parts) > 1:
            return parts[1].strip()[:20]
    return ""


async def tekshir(handler, event, data):
    sql("INSERT OR IGNORE INTO users (id) VALUES (?)", event.from_user.id)
    if is_admin(event):
        return await handler(event, data)
    if isinstance(event, CallbackQuery) and event.data.startswith("check:"):
        return await handler(event, data)

    qolgan = await qolgan_kanallar(data["bot"], event.from_user.id)
    if not qolgan:
        return await handler(event, data)

    # Agar foydalanuvchi ochiq kanaldagi deep-link (/start 12) orqali kelgan bo'lsa, kodni saqlab qolamiz
    pending_code = extract_start_code(event)
    rows = [[btn(f"📢 {n}", url=f"https://t.me/{n[1:]}")] for n in qolgan]
    rows.append([btn("✅ Tekshirish", f"check:{pending_code}")])
    matn = "Botdan foydalanish uchun avval quyidagi kanallarga qo'shiling:"
    if isinstance(event, CallbackQuery):
        await event.answer(
            "Avval barcha kanallarga qo'shiling!", show_alert=True
        )
        await event.message.answer(matn, reply_markup=kb(rows))
    else:
        await event.answer(matn, reply_markup=kb(rows))


dp.message.filter(F.chat.type == "private")
dp.callback_query.filter(F.message.chat.type == "private")
dp.message.middleware(tekshir)
dp.callback_query.middleware(tekshir)


@dp.callback_query(F.data.startswith("check:"))
async def check(c: CallbackQuery, bot: Bot):
    kod = c.data.split(":", 1)[1]
    if await qolgan_kanallar(bot, c.from_user.id):
        await c.answer("Hali hammasiga qo'shilmadingiz.", show_alert=True)
        return
    await c.answer("Rahmat! Obuna tasdiqlandi.")
    if kod:
        await yubor(c.message, bot, kod)
    else:
        await c.message.answer(XUSH, reply_markup=MENU)


# ==================== KINO YUBORISH VA MATN ====================
def kino_matn(k, kod: str, korish_soni: int) -> str:
    r = sql("SELECT AVG(ball) a, COUNT(*) n FROM baho WHERE kod=?", kod).fetchone()
    reyting = f"{r['a']:.1f} ({r['n']} ta baho)" if r["n"] else "hali yo'q"
    return (
        f"🎬 {k['nom']}\n\n"
        f"{k['info']}\n\n"
        f"🔢 Kod: {kod}\n"
        f"👁 Ko'rishlar: {korish_soni}\n"
        f"⭐ Reyting: {reyting}"
    )[:1000]


def kino_kb(kod: str):
    return kb([
        [btn(f"{i}⭐", f"baho:{i}:{kod}") for i in range(1, 6)],
        [btn("❤️ Saqlash / o'chirish", f"save:{kod}")],
    ])


async def yubor(m: Message, bot: Bot, kod: str):
    k = sql("SELECT * FROM kino WHERE kod=?", kod).fetchone()
    if not k:
        await m.answer(
            "Ushbu kodli film hali yuklanmagan. Marhamat, kinolar va treylerlar kanalini ko'ring:",
            reply_markup=kb([[btn("🎞 Treylerlar va kodlar", url=get_trailer_url())]]),
        )
        return

    yangi_korish = k["korish"] + 1
    sql("UPDATE kino SET korish=? WHERE kod=?", yangi_korish, kod)
    caption = kino_matn(k, kod, yangi_korish)
    markup = kino_kb(kod)

    # 1-usul (asosiy): Yopiq baza kanaldan copy_message
    if k["storage_chat_id"] and k["storage_msg_id"]:
        try:
            await bot.copy_message(
                chat_id=m.chat.id,
                from_chat_id=k["storage_chat_id"],
                message_id=k["storage_msg_id"],
                caption=caption,
                reply_markup=markup,
            )
            return
        except Exception as e:
            print(f"[XATO] Baza kanaldan yuborilmadi (kod={kod}):", e)

    # 2-usul (zaxira): file_id orqali yuborish
    if k["file_id"]:
        try:
            await m.answer_video(k["file_id"], caption=caption, reply_markup=markup)
            return
        except Exception as e:
            print(f"[XATO] file_id bilan yuborilmadi (kod={kod}):", e)

    await m.answer("Kino fayli topilmadi yoki o'chirib yuborilgan. Adminga xabar bering.")


async def royxat(m: Message, sarlavha: str, qatorlar):
    if not qatorlar:
        await m.answer("Hozircha bo'sh.")
        return
    await m.answer(
        sarlavha,
        reply_markup=kb(
            [[btn(f"{q['kod']} — {q['nom'][:40]}", f"see:{q['kod']}")] for q in qatorlar]
        ),
    )


# ==================== UMUMIY BUYRUQLAR ====================
@dp.message(CommandStart())
async def start(m: Message, command: CommandObject, state: FSMContext, bot: Bot):
    await state.clear()
    if command.args:
        await yubor(m, bot, command.args.strip())
    else:
        await m.answer(XUSH, reply_markup=MENU)


@dp.message(F.text == "❌ Bekor qilish")
async def bekor(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Bekor qilindi.", reply_markup=MENU)


@dp.message(Command("admin"), is_admin)
async def panel(m: Message, state: FSMContext):
    await state.clear()
    baza_id = get_baza_id()
    holat = f"ulangani: <code>{baza_id}</code>" if baza_id else "ulanmagan ⚠️"
    await m.answer(
        f"🛠 Admin panel\n🗄 Yopiq baza kanal: {holat}",
        reply_markup=PANEL,
        parse_mode="HTML",
    )


# ==================== FOYDALANUVCHI MENYUSI ====================
TUGMALAR = {
    "🔍 Qidirish",
    "🎲 Tasodifiy",
    "🔥 Top",
    "🆕 Yangi",
    "⭐ Reyting",
    "❤️ Saqlanganlar",
    "👤 Hisobim",
    "✍️ Adminga yozish",
}


@dp.message(F.text.in_(TUGMALAR))
async def menyu(m: Message, state: FSMContext, bot: Bot):
    await state.clear()
    t, uid = m.text, m.from_user.id
    if t == "🔍 Qidirish":
        await m.answer("Film kodini yoki nomini yozing.", reply_markup=MENU)
    elif t == "🎲 Tasodifiy":
        k = sql("SELECT kod FROM kino ORDER BY RANDOM() LIMIT 1").fetchone()
        if k:
            await yubor(m, bot, k["kod"])
        else:
            await m.answer("Hozircha kino yo'q.")
    elif t == "👤 Hisobim":
        s = sql("SELECT sana FROM users WHERE id=?", uid).fetchone()
        n = sql("SELECT COUNT(*) n FROM saqlangan WHERE user_id=?", uid).fetchone()["n"]
        await m.answer(
            f"🆔 {uid}\n📅 Ro'yxatdan o'tgan: {s['sana']}\n❤️ Saqlangan: {n}"
        )
    elif t == "✍️ Adminga yozish":
        await state.set_state(S.murojaat)
        await m.answer(
            "Xabaringizni yozing. Kino so'rashingiz ham mumkin.",
            reply_markup=BEKOR,
        )
    else:
        q, p = {
            "🔥 Top": ("SELECT kod, nom FROM kino ORDER BY korish DESC LIMIT 10", ()),
            "🆕 Yangi": ("SELECT kod, nom FROM kino ORDER BY rowid DESC LIMIT 10", ()),
            "⭐ Reyting": (
                "SELECT kino.kod, nom FROM kino JOIN baho USING (kod) "
                "GROUP BY kino.kod ORDER BY AVG(ball) DESC, COUNT(*) DESC LIMIT 10",
                (),
            ),
            "❤️ Saqlanganlar": (
                "SELECT kino.kod, nom FROM saqlangan JOIN kino USING (kod) "
                "WHERE user_id=? ORDER BY saqlangan.rowid DESC LIMIT 50",
                (uid,),
            ),
        }[t]
        await royxat(m, t, sql(q, *p).fetchall())


@dp.message(S.murojaat)
async def murojaat(m: Message, state: FSMContext, bot: Bot):
    await state.clear()
    await bot.send_message(
        OWNER,
        f"✉️ Yangi murojaat. Foydalanuvchi ID: {m.from_user.id}\n"
        f"Javob berish: /javob {m.from_user.id} matn",
    )
    await m.copy_to(OWNER)
    await m.answer("✅ Adminga yuborildi.", reply_markup=MENU)


@dp.message(Command("javob"), is_admin)
async def javob(m: Message, bot: Bot):
    q = (m.text or "").split(maxsplit=2)
    try:
        await bot.send_message(int(q[1]), f"👤 Admin javobi:\n{q[2]}")
        await m.answer("✅ Yuborildi.")
    except Exception:
        await m.answer("Yuborilmadi. Shakli: /javob ID matn")


@dp.callback_query(F.data.startswith("see:"))
async def korish(c: CallbackQuery, bot: Bot):
    await c.answer()
    await yubor(c.message, bot, c.data[4:])


@dp.callback_query(F.data.startswith("baho:"))
async def baholash(c: CallbackQuery):
    _, ball, kod = c.data.split(":", 2)
    sql("INSERT OR REPLACE INTO baho VALUES (?,?,?)", c.from_user.id, kod, int(ball))
    await c.answer(f"Bahoyingiz: {ball}⭐")
    # Caption'dagi reytingni darhol yangilab qo'yish
    k = sql("SELECT * FROM kino WHERE kod=?", kod).fetchone()
    if k:
        try:
            await c.message.edit_caption(
                caption=kino_matn(k, kod, k["korish"]),
                reply_markup=kino_kb(kod),
            )
        except TelegramBadRequest:
            pass


@dp.callback_query(F.data.startswith("save:"))
async def saqlash(c: CallbackQuery):
    p = (c.from_user.id, c.data[5:])
    if sql("DELETE FROM saqlangan WHERE user_id=? AND kod=?", *p).rowcount:
        await c.answer("Saqlanganlardan olib tashlandi.")
    else:
        sql("INSERT INTO saqlangan VALUES (?,?)", *p)
        await c.answer("❤️ Saqlandi.")


# ==================== ADMIN: YOPIQ BAZA KANAL ====================
@dp.callback_query(F.data == "baza", is_admin)
async def baza_menu(c: CallbackQuery, state: FSMContext):
    await state.set_state(S.baza)
    joriy = get_baza_id()
    matn = (
        f"🗄 Hozirgi yopiq baza kanal ID: <code>{joriy}</code>\n\n"
        if joriy
        else "🗄 Yopiq baza kanal hali ulanmagan.\n\n"
    )
    matn += (
        "Yopiq kanalni ulash uchun:\n"
        "1. Botni yopiq kanalga <b>admin</b> qiling.\n"
        "2. O'sha yopiq kanaldan istalgan bitta xabarni shu yerga <b>forward (uzatib)</b> yuboring "
        "yoki kanal ID sini yozing (masalan: <code>-1001234567890</code>)."
    )
    await c.message.answer(matn, reply_markup=BEKOR, parse_mode="HTML")
    await c.answer()


@dp.message(S.baza, is_admin)
async def baza_saqla(m: Message, state: FSMContext, bot: Bot):
    chat_id = None
    if isinstance(m.forward_origin, MessageOriginChannel):
        chat_id = m.forward_origin.chat.id
    elif m.text and (m.text.strip().lstrip("-").isdigit()):
        chat_id = int(m.text.strip())

    if not chat_id:
        await m.answer(
            "Yopiq kanaldan xabar forward qiling yoki to'g'ri ID yuboring (-100...)."
        )
        return

    try:
        chat = await bot.get_chat(chat_id)
        member = await bot.get_chat_member(chat_id, bot.id)
        if member.status not in ("administrator", "creator"):
            await m.answer("Bot bu kanalda admin emas! Avval admin qiling.")
            return
    except Exception as e:
        await m.answer(f"Kanalni tekshirib bo'lmadi: {e}")
        return

    set_setting("baza_kanal_id", str(chat_id))
    await state.clear()
    await m.answer(
        f"✅ Yopiq baza kanal ulandi!\n\nNomi: {chat.title}\nID: <code>{chat_id}</code>",
        reply_markup=MENU,
        parse_mode="HTML",
    )


# ==================== ADMIN: KINO QO'SHISH ====================
async def sorash(c: CallbackQuery, state: FSMContext, holat: State, matn: str):
    await state.set_state(holat)
    await c.message.answer(matn, reply_markup=BEKOR)
    await c.answer()


@dp.callback_query(F.data == "add", is_admin)
async def add(c: CallbackQuery, state: FSMContext):
    baza_id = get_baza_id()
    eslatma = (
        "1/4. To'liq kinoni yuboring:\n"
        "• Yopiq baza kanaldan <b>forward</b> qilsangiz (tavsiya etiladi), qayta yuklanmaydi.\n"
        "• Yoki to'g'ridan-to'g'ri video yuboring — bot uni avtomatik baza kanalga saqlaydi."
        if baza_id
        else "1/4. Videoni yuboring.\n"
        "(Maslahat: Avval /admin → 🗄 Baza kanal orqali yopiq kanalni ulang!)"
    )
    await state.set_state(S.video)
    await c.message.answer(eslatma, reply_markup=BEKOR, parse_mode="HTML")
    await c.answer()


async def saqla_video_manba(m: Message, bot: Bot):
    """Forward qilingan yoki yuborilgan videoni (storage_chat_id, storage_msg_id, file_id) ga aylantiradi."""
    baza_id = get_baza_id()
    file_id = m.video.file_id
    storage_chat_id = None
    storage_msg_id = None

    # Agar video yopiq baza kanaldan forward qilingan bo'lsa — to'g'ridan-to'g'ri bog'laymiz
    if (
        isinstance(m.forward_origin, MessageOriginChannel)
        and baza_id
        and m.forward_origin.chat.id == baza_id
    ):
        storage_chat_id = m.forward_origin.chat.id
        storage_msg_id = m.forward_origin.message_id
    elif isinstance(m.forward_origin, MessageOriginChannel) and not baza_id:
        # Baza kanal alohida sozlanmagan bo'lsa ham, bot u kanalda admin bo'lsa bog'lab qo'yamiz
        try:
            a = await bot.get_chat_member(m.forward_origin.chat.id, bot.id)
            if a.status in ("administrator", "creator"):
                storage_chat_id = m.forward_origin.chat.id
                storage_msg_id = m.forward_origin.message_id
        except Exception:
            pass
    elif baza_id:
        # Admin to'g'ridan-to'g'ri video yuborgan bo'lsa — baza kanalga nusxalab qo'yamiz
        try:
            copied = await bot.copy_message(
                chat_id=baza_id,
                from_chat_id=m.chat.id,
                message_id=m.message_id,
            )
            storage_chat_id = baza_id
            storage_msg_id = copied.message_id
        except Exception as e:
            print("[OGOHLANTIRISH] Baza kanalga nusxalanmadi:", e)

    return storage_chat_id, storage_msg_id, file_id


@dp.message(S.video, F.video, is_admin)
async def add_video(m: Message, state: FSMContext, bot: Bot):
    s_chat, s_msg, file_id = await saqla_video_manba(m, bot)
    await state.update_data(
        file_id=file_id,
        storage_chat_id=s_chat,
        storage_msg_id=s_msg,
    )
    await state.set_state(S.kod)
    n = sql("SELECT COALESCE(MAX(CAST(kod AS INTEGER)),0)+1 n FROM kino").fetchone()["n"]
    holat = (
        "✅ Yopiq baza kanalga bog'landi."
        if (s_chat and s_msg)
        else "ℹ️ Faqat file_id bilan saqlandi (baza kanal ulanmagan)."
    )
    await m.answer(
        f"{holat}\n2/4. Kodni tanlang yoki o'zingiz yozing.",
        reply_markup=reply([str(n)], ["❌ Bekor qilish"]),
    )


@dp.message(S.video, is_admin)
async def add_video_noto(m: Message):
    await m.answer("Iltimos, video fayl yuboring (yoki yopiq kanaldan forward qiling).")


@dp.message(S.kod, F.text, is_admin)
async def add_kod(m: Message, state: FSMContext):
    kod = m.text.strip()
    if not (kod.isascii() and kod.isalnum() and len(kod) <= 20):
        await m.answer("Kod faqat harf va raqamlardan iborat bo'lsin (20 tagacha).")
    elif sql("SELECT 1 FROM kino WHERE kod=?", kod).fetchone():
        await m.answer("Bu kod band. Boshqasini yozing.")
    else:
        await state.update_data(kod=kod)
        await state.set_state(S.nom)
        await m.answer("3/4. Kino nomini yozing.", reply_markup=BEKOR)


@dp.message(S.nom, F.text, is_admin)
async def add_nom(m: Message, state: FSMContext):
    await state.update_data(nom=m.text.strip())
    await state.set_state(S.info)
    await m.answer("4/4. Ma'lumot yozing (janr, yil, til, sifat).")


@dp.message(S.info, F.text, is_admin)
async def add_info(m: Message, state: FSMContext, bot: Bot):
    d = await state.get_data()
    sql(
        "INSERT OR REPLACE INTO kino "
        "(kod, file_id, storage_chat_id, storage_msg_id, nom, info) "
        "VALUES (?,?,?,?,?,?)",
        d["kod"],
        d["file_id"],
        d.get("storage_chat_id"),
        d.get("storage_msg_id"),
        d["nom"],
        m.text.strip(),
    )
    me = await bot.get_me()
    deep_link = f"https://t.me/{me.username}?start={d['kod']}"
    await state.clear()
    await m.answer(
        f"✅ Kino saqlandi!\n\n"
        f"🎬 Nomi: {d['nom']}\n"
        f"🔢 Kod: <code>{d['kod']}</code>\n"
        f"🔗 Ochiq kanal tugmasi uchun havola:\n<code>{deep_link}</code>\n\n"
        f"Ochiq kanaldagi treyler ostiga shu kodni yozing yoki havolani tugma qilib qo'ying.",
        reply_markup=MENU,
        parse_mode="HTML",
    )
    await m.answer("🛠 Admin panel", reply_markup=PANEL)


# ==================== ADMIN: TAHRIRLASH ====================
@dp.callback_query(F.data.startswith("list:"), is_admin)
async def kinolar(c: CallbackQuery):
    bet = int(c.data[5:])
    q = sql(
        "SELECT kod, nom FROM kino ORDER BY rowid DESC LIMIT 9 OFFSET ?", bet * 8
    ).fetchall()
    rows = [[btn(f"{x['kod']} — {x['nom'][:40]}", f"kino:{x['kod']}")] for x in q[:8]]
    nav = (
        ([btn("⬅️", f"list:{bet - 1}")] if bet else [])
        + ([btn("➡️", f"list:{bet + 1}")] if len(q) > 8 else [])
    )
    if nav:
        rows.append(nav)
    await c.message.answer(
        "Kinoni tanlang:" if q else "Kino yo'q.", reply_markup=kb(rows)
    )
    await c.answer()


@dp.callback_query(F.data.startswith("kino:"), is_admin)
async def bitta(c: CallbackQuery, bot: Bot):
    kod = c.data[5:]
    k = sql("SELECT * FROM kino WHERE kod=?", kod).fetchone()
    if k:
        me = await bot.get_me()
        manba = (
            f"Baza kanal (msg #{k['storage_msg_id']})"
            if k["storage_chat_id"] and k["storage_msg_id"]
            else "Faqat file_id"
        )
        await c.message.answer(
            f"🎬 {k['nom']}\n{k['info']}\n\n"
            f"🔢 Kod: {kod}\n"
            f"👁 Ko'rishlar: {k['korish']}\n"
            f"🗄 Manba: {manba}\n"
            f"🔗 Havola: https://t.me/{me.username}?start={kod}"[:4000],
            reply_markup=kb([
                [btn("✏️ Nomi", f"edit:nom:{kod}"), btn("✏️ Ma'lumot", f"edit:info:{kod}")],
                [btn("🎞 Video", f"edit:video:{kod}"), btn("🗑 O'chirish", f"del:{kod}")],
            ]),
        )
    await c.answer()


@dp.callback_query(F.data.startswith("edit:"), is_admin)
async def tahrir(c: CallbackQuery, state: FSMContext):
    _, maydon, kod = c.data.split(":", 2)
    await state.update_data(maydon=maydon, kod=kod)
    await sorash(
        c,
        state,
        S.edit,
        "Yangi videoni yuboring (yoki baza kanaldan forward qiling)."
        if maydon == "video"
        else "Yangi matnni yuboring.",
    )


@dp.message(S.edit, is_admin)
async def tahrir_saqla(m: Message, state: FSMContext, bot: Bot):
    d = await state.get_data()
    maydon = d["maydon"]
    if maydon == "video":
        if not m.video:
            await m.answer("Video fayl yuboring.")
            return
        s_chat, s_msg, file_id = await saqla_video_manba(m, bot)
        sql(
            "UPDATE kino SET file_id=?, storage_chat_id=?, storage_msg_id=? WHERE kod=?",
            file_id,
            s_chat,
            s_msg,
            d["kod"],
        )
    elif maydon in ("nom", "info"):
        if not m.text:
            await m.answer("Matn yuboring.")
            return
        sql(f"UPDATE kino SET {maydon}=? WHERE kod=?", m.text.strip(), d["kod"])
    else:
        return

    await state.clear()
    await m.answer("✅ Yangilandi.", reply_markup=MENU)


@dp.callback_query(F.data.startswith("del:"), is_admin)
async def ochir_sorov(c: CallbackQuery):
    await c.message.answer(
        "Rostdan o'chirilsinmi?",
        reply_markup=kb([[btn("Ha, o'chirish", f"yes:{c.data[4:]}")]]),
    )
    await c.answer()


@dp.callback_query(F.data.startswith("yes:"), is_admin)
async def ochir(c: CallbackQuery):
    kod = c.data[4:]
    for jadval in ("kino", "baho", "saqlangan"):
        sql(f"DELETE FROM {jadval} WHERE kod=?", kod)
    await c.message.edit_text("🗑 O'chirildi (yopiq baza kanaldagi asl fayl saqlanib qoladi).")
    await c.answer()


# ==================== ADMIN: OCHIQ / OBUNA KANALLAR ====================
@dp.callback_query(F.data == "kadd", is_admin)
async def kadd(c: CallbackQuery, state: FSMContext):
    await sorash(
        c,
        state,
        S.kanal,
        "Majburiy obuna (ochiq treyler) kanalini qo'shish:\n"
        "Avval botni kanalga admin qiling, keyin @username yuboring.",
    )


@dp.message(S.kanal, F.text, is_admin)
async def kanal_saqla(m: Message, state: FSMContext, bot: Bot):
    nom = m.text.strip()
    try:
        a = await bot.get_chat_member(nom, bot.id)
        ok = nom.startswith("@") and a.status in ("administrator", "creator")
    except Exception:
        ok = False
    if not ok:
        await m.answer(
            "Bo'lmadi. @username to'g'riligini va bot kanalda adminligini tekshiring."
        )
        return
    sql("INSERT OR IGNORE INTO kanal VALUES (?)", nom)
    # Birinchi qo'shilgan ochiq kanalni default treyler havolasi qilib qo'yamiz
    if not get_setting("treyler_kanal"):
        set_setting("treyler_kanal", f"https://t.me/{nom[1:]}")
    await state.clear()
    await m.answer(f"✅ Kanal qo'shildi: {nom}", reply_markup=MENU)


@dp.callback_query(F.data == "klist", is_admin)
async def klist(c: CallbackQuery):
    q = sql("SELECT nom FROM kanal").fetchall()
    await c.message.answer(
        "O'chirish uchun kanalni bosing:" if q else "Obuna kanal yo'q.",
        reply_markup=kb([[btn(f"🗑 {x['nom']}", f"kdel:{x['nom']}")] for x in q]),
    )
    await c.answer()


@dp.callback_query(F.data.startswith("kdel:"), is_admin)
async def kdel(c: CallbackQuery):
    sql("DELETE FROM kanal WHERE nom=?", c.data[5:])
    await c.message.edit_text("✅ Kanal olib tashlandi.")
    await c.answer()


# ==================== ADMIN: ADMINLAR (faqat bosh admin) ====================
@dp.callback_query(F.data.in_({"aadd", "alist"}) | F.data.startswith("adel:"), F.from_user.id != OWNER)
async def ruxsat_yoq(c: CallbackQuery):
    await c.answer("Faqat bosh admin uchun.", show_alert=True)


@dp.callback_query(F.data == "aadd", is_admin)
async def aadd(c: CallbackQuery, state: FSMContext):
    await sorash(
        c,
        state,
        S.admin,
        "Yangi adminning ID raqamini yuboring (👤 Hisobim bo'limida ko'rinadi).",
    )


@dp.message(S.admin, F.text, is_admin)
async def admin_saqla(m: Message, state: FSMContext):
    if not m.text.isdigit():
        await m.answer("Faqat raqam yuboring.")
        return
    sql("INSERT OR IGNORE INTO admins VALUES (?)", int(m.text))
    await state.clear()
    await m.answer("✅ Admin qo'shildi.", reply_markup=MENU)


@dp.callback_query(F.data == "alist", is_admin)
async def alist(c: CallbackQuery):
    q = sql("SELECT id FROM admins").fetchall()
    await c.message.answer(
        "O'chirish uchun adminni bosing:" if q else "Qo'shimcha admin yo'q.",
        reply_markup=kb([[btn(f"🗑 {x['id']}", f"adel:{x['id']}")] for x in q]),
    )
    await c.answer()


@dp.callback_query(F.data.startswith("adel:"), F.from_user.id == OWNER)
async def adel(c: CallbackQuery):
    sql("DELETE FROM admins WHERE id=?", int(c.data[5:]))
    await c.message.edit_text("✅ Admin olib tashlandi.")
    await c.answer()


# ==================== ADMIN: STATISTIKA VA XABAR ====================
@dp.callback_query(F.data == "stat", is_admin)
async def statistika(c: CallbackQuery):
    s = sql("""
        SELECT
            (SELECT COUNT(*) FROM users) u,
            (SELECT COUNT(*) FROM users WHERE sana=CURRENT_DATE) b,
            (SELECT COUNT(*) FROM kino) k,
            (SELECT COALESCE(SUM(korish),0) FROM kino) v
    """).fetchone()
    baza_id = get_baza_id()
    await c.message.answer(
        f"📊 Foydalanuvchilar: {s['u']}\n"
        f"Bugun qo'shilgan: {s['b']}\n"
        f"Kinolar: {s['k']}\n"
        f"Ko'rishlar: {s['v']}\n"
        f"Yopiq baza ID: {baza_id or 'ulanmagan'}"
    )
    await c.answer()


@dp.callback_query(F.data == "xabar", is_admin)
async def xabar(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.xabar, "Hammaga yuboriladigan xabarni yuboring.")


@dp.message(S.xabar, is_admin)
async def tarqatish(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("⏳ Yuborilmoqda...", reply_markup=MENU)
    soni = 0
    blok = 0
    for u in sql("SELECT id FROM users").fetchall():
        uid = u["id"]
        for _ in range(2):
            try:
                await m.copy_to(uid)
                soni += 1
                break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 0.5)
            except (TelegramForbiddenError, TelegramBadRequest):
                blok += 1
                break
            except Exception:
                break
        await asyncio.sleep(0.05)
    await m.answer(f"✅ {soni} kishiga yuborildi.\n🚫 Yetib bormadi (bloklagan): {blok}")


# ==================== KOD YOKI NOM QIDIRISH (eng oxirida) ====================
@dp.message(F.text)
async def matn_qidir(m: Message, bot: Bot):
    t = m.text.strip()
    if sql("SELECT 1 FROM kino WHERE kod=?", t).fetchone():
        await yubor(m, bot, t)
        return

    topildi = sql(
        "SELECT kod, nom FROM kino WHERE nom LIKE ? LIMIT 10", f"%{t}%"
    ).fetchall()
    # Kirill / Unicode nomlarda SQLite LIKE katta-kichik harfni farqlagani uchun zaxira qidiruv
    if not topildi and not t.isdigit():
        t_low = t.casefold()
        barcha = sql("SELECT kod, nom FROM kino").fetchall()
        topildi = [x for x in barcha if t_low in (x["nom"] or "").casefold()][:10]

    if topildi and not t.isdigit():
        await royxat(m, "Topildi:", topildi)
    else:
        await yubor(m, bot, t)


async def main():
    if not TOKEN or not OWNER:
        raise SystemExit("BOT_TOKEN va ADMIN_ID ni o'rnating")
    await dp.start_polling(Bot(TOKEN))


if __name__ == "__main__":
    asyncio.run(main())
