import asyncio
import difflib
import os
import re
import sqlite3
import time
from urllib.parse import quote

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton,
                           InlineKeyboardMarkup, InlineQuery, InlineQueryResultArticle,
                           InputTextMessageContent, KeyboardButton, Message,
                           ReplyKeyboardMarkup)

TOKEN = os.getenv("BOT_TOKEN")
OWNER = int(os.getenv("ADMIN_ID", "0"))               # bosh admin (siz)
TRAILER = os.getenv("TRAILER", "").strip()

db = sqlite3.connect("kino.db")
db.row_factory = sqlite3.Row
db.execute("PRAGMA journal_mode=WAL;")
SCHEMA = """
CREATE TABLE IF NOT EXISTS kino (
    kod TEXT PRIMARY KEY, file_id TEXT, nom TEXT, info TEXT,
    korish INTEGER DEFAULT 0, src_chat INTEGER, src_msg INTEGER, qisqa TEXT, janr TEXT);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, sana TEXT DEFAULT CURRENT_DATE, ref_by INTEGER);
CREATE TABLE IF NOT EXISTS baho (
    user_id INTEGER, kod TEXT, ball INTEGER, PRIMARY KEY (user_id, kod));
CREATE TABLE IF NOT EXISTS saqlangan (
    user_id INTEGER, kod TEXT, PRIMARY KEY (user_id, kod));
CREATE TABLE IF NOT EXISTS kanal (nom TEXT PRIMARY KEY, post INTEGER DEFAULT 0, havola TEXT, sarlavha TEXT, tur TEXT);
CREATE TABLE IF NOT EXISTS korgan (user_id INTEGER, nom TEXT, PRIMARY KEY (user_id, nom));
CREATE TABLE IF NOT EXISTS admins (id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS baza (chat_id INTEGER PRIMARY KEY, nom TEXT);
CREATE TABLE IF NOT EXISTS banned (id INTEGER PRIMARY KEY);
"""
USTUNLAR = (("kino", "src_chat INTEGER"), ("kino", "src_msg INTEGER"),
                        ("kino", "qisqa TEXT"), ("kino", "janr TEXT"), ("kanal", "post INTEGER DEFAULT 0"), ("kanal", "havola TEXT"), ("kanal", "sarlavha TEXT"), ("kanal", "tur TEXT"),
            ("users", "ref_by INTEGER"))


def init_db():
    """Jadvallarni yaratadi va eski bazalarni yangilaydi (ishga tushganda va tiklagandan keyin)."""
    db.executescript(SCHEMA)
    for jadval, ustun in USTUNLAR:
        try:
            db.execute(f"ALTER TABLE {jadval} ADD COLUMN {ustun}")
            db.commit()
        except sqlite3.OperationalError:
            pass


init_db()
dp = Dispatcher()


def sql(q, *p):
    with db:
        return db.execute(q, p)


def is_admin(event):
    uid = event.from_user.id
    return uid == OWNER or bool(sql("SELECT 1 FROM admins WHERE id=?", uid).fetchone())


def btn(text, data=None, url=None):
    return InlineKeyboardButton(text=text, callback_data=data, url=url)


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


# --- QIDIRUV YORDAMCHILARI ---
_KIR = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j",
        "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
        "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "x", "ц": "ts",
        "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu",
        "я": "ya", "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h"}


def norm(t):
    """Kichik harf, kirill -> lotin, o'/g' belgilari va tinish belgilarisiz."""
    t = (t or "").lower()
    for a in "ʻʼ'`’‘":
        t = t.replace(a, "")
    t = "".join(_KIR.get(ch, ch) for ch in t)
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", t).split())


def qidiruv_bahosi(q, nom, janr=""):
    n, nn = norm(q), norm(nom)
    if not n:
        return 0.0
    if n == norm(janr):
        return 2.5
    if n in nn:
        return 2.0 + len(n) / max(len(nn), 1)
    ball = difflib.SequenceMatcher(None, n, nn).ratio()
    for w in nn.split():
        ball = max(ball, difflib.SequenceMatcher(None, n, w).ratio())
    return ball if ball >= 0.65 else 0.0


def qidir(q, limit=10):
    natija = []
    for r in sql("SELECT kod, nom, janr FROM kino").fetchall():
        b = qidiruv_bahosi(q, r["nom"], r["janr"] or "")
        if b:
            natija.append((b, r))
    natija.sort(key=lambda x: -x[0])
    return [r for _, r in natija[:limit]]
# --- /QIDIRUV ---


JANRLAR = ["Jangari", "Komediya", "Drama", "Qo'rqinchli", "Fantastika", "Multfilm",
           "Melodrama", "Sarguzasht", "Triller", "Tarixiy", "Boshqa"]


def kanal_id(nom):
    """@username yoki -100... (maxfiy kanal) ni Telegram so'raydigan ko'rinishga o'tkazadi."""
    return int(nom) if nom.lstrip("-").isdigit() else nom


def kanal_havola(k):
    if k["havola"]:
        return k["havola"]
    return f"https://t.me/{k['nom'][1:]}" if k["nom"].startswith("@") else None


def kanal_nomi(k):
    return k["sarlavha"] or k["nom"]


def trailer_url():
    """Treyler havolasi: TRAILER o'zgaruvchisi, bo'lmasa e'lon/birinchi majburiy kanal."""
    if TRAILER:
        return TRAILER
    k = sql("SELECT * FROM kanal WHERE COALESCE(tur, 'kanal')='kanal' ORDER BY post DESC LIMIT 1").fetchone()
    return (kanal_havola(k) if k else None) or "https://t.me/telegram"


def start_kodi(event) -> str:
    """'/start 101' dagi kodni oladi (havola orqali kelganlar uchun)."""
    if isinstance(event, Message) and event.text and event.text.startswith("/start "):
        return event.text.split(maxsplit=1)[1].strip()[:20]
    return ""


def reply(*rows):
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
        [KeyboardButton(text=t) for t in r] for r in rows])


MENU = reply(["🔍 Qidirish", "🎭 Janrlar"], ["🎲 Tasodifiy", "🔥 Top"],
             ["🆕 Yangi", "⭐ Reyting"], ["❤️ Saqlanganlar", "👤 Hisobim"],
             ["✍️ Adminga yozish"])
BEKOR = reply(["❌ Bekor qilish"])
PANEL = kb([
    [btn("🎬 Kino qo'shish", "add"), btn("✏️ Tahrirlash", "list:0")],
    [btn("📢 Majburiy kanal +", "kadd"), btn("📝 Majburiy kanallar", "klist")],
    [btn("🔗 Havola + (Instagram)", "hadd")],
    [btn("🗄 Baza kanal +", "badd"), btn("🗂 Baza kanallar", "blist")],
    [btn("📊 Statistika", "stat"), btn("📨 Xabar yuborish", "xabar")],
    [btn("👑 Admin qo'shish", "aadd"), btn("👥 Adminlar", "alist")],
])
XUSH = "Xush kelibsiz! 🎬 Film kodini yoki nomini yuboring."


class S(StatesGroup):
    video = State()
    kod = State()
    nom = State()
    info = State()
    edit = State()
    kanal = State()
    admin = State()
    xabar = State()
    murojaat = State()
    baza = State()
    tiklash = State()
    toliq = State()
    janr = State()
    hnom = State()
    hurl = State()


# ---------- MAJBURIY OBUNA ----------
async def qolgan_kanallar(bot: Bot, uid: int):
    qolgan = []
    for k in sql("SELECT * FROM kanal WHERE COALESCE(tur, 'kanal')='kanal'").fetchall():
        try:
            a = await bot.get_chat_member(kanal_id(k["nom"]), uid)
            azo = a.is_member if a.status == "restricted" else a.status not in ("left", "kicked")
        except Exception as e:
            # bot kanalda admin bo'lmasa yoki kanal o'chsa, hammani bloklab qo'ymaymiz
            print("[OGOHLANTIRISH]", k["nom"], "tekshirilmadi (bot adminmi?):", e)
            continue
        if not azo:
            qolgan.append(k)
    return qolgan


def qolgan_havolalar(uid: int):
    """Instagram kabi tekshirib bo'lmaydigan havolalar: foydalanuvchi ochib ko'rganmi."""
    return sql("SELECT * FROM kanal WHERE tur='havola' AND nom NOT IN "
               "(SELECT nom FROM korgan WHERE user_id=?)", uid).fetchall()


async def tekshir(handler, event, data):
    uid = event.from_user.id
    yangi = not sql("SELECT 1 FROM users WHERE id=?", uid).fetchone()
    sql("INSERT OR IGNORE INTO users (id) VALUES (?)", uid)
    kod0 = start_kodi(event)
    if yangi and kod0.startswith("ref_") and kod0[4:].isdigit() and int(kod0[4:]) != uid:
        sql("UPDATE users SET ref_by=? WHERE id=?", int(kod0[4:]), uid)
    if not is_admin(event) and sql("SELECT 1 FROM banned WHERE id=?", event.from_user.id).fetchone():
        return
    if is_admin(event) or (isinstance(event, CallbackQuery)
                           and (event.data or "").startswith(("check", "lnk:"))):
        return await handler(event, data)
    qolgan = await qolgan_kanallar(data["bot"], uid)
    havolalar = qolgan_havolalar(uid)
    if not qolgan and not havolalar:
        return await handler(event, data)
    rows = [[btn(f"📢 {kanal_nomi(k)}", url=kanal_havola(k))] for k in qolgan if kanal_havola(k)]
    rows += [[btn(f"🔗 {k['sarlavha']}", f"lnk:{k['nom']}")] for k in havolalar]
    rows.append([btn("✅ Tekshirish", f"check:{start_kodi(event)}")])
    matn = "Botdan foydalanish uchun avval quyidagilarga qo'shiling, so'ng «✅ Tekshirish»ni bosing."
    if isinstance(event, CallbackQuery):
        await event.answer(matn, show_alert=True)
    else:
        await event.answer(matn, reply_markup=kb(rows))


dp.message.filter(F.chat.type == "private")
dp.message.middleware(tekshir)
dp.callback_query.middleware(tekshir)


@dp.callback_query(F.data.startswith("check"))
async def check(c: CallbackQuery, bot: Bot):
    if await qolgan_kanallar(bot, c.from_user.id):
        await c.answer("Hali hamma kanalga qo'shilmadingiz.", show_alert=True)
    elif qolgan_havolalar(c.from_user.id):
        await c.answer("Avval 🔗 tugmalarni bosib, havolalarni oching.", show_alert=True)
    else:
        await c.answer("Rahmat!")
        await c.message.answer(XUSH, reply_markup=MENU)
        kod = c.data.partition(":")[2]
        if kod and not kod.startswith("ref_"):
            await yubor(c.message, kod)


@dp.callback_query(F.data.startswith("lnk:"))
async def havola_och(c: CallbackQuery):
    nom = c.data[4:]
    k = sql("SELECT * FROM kanal WHERE nom=? AND tur='havola'", nom).fetchone()
    if not k:
        await c.answer("Havola topilmadi.", show_alert=True)
        return
    sql("INSERT OR IGNORE INTO korgan VALUES (?, ?)", c.from_user.id, nom)
    await c.message.answer(f"👇 {k['sarlavha']} sahifasiga o'ting, so'ng «✅ Tekshirish»ni bosing.",
                           reply_markup=kb([[btn(f"🔗 {k['sarlavha']}", url=k["havola"])]]))
    await c.answer()


# ---------- UMUMIY ----------
@dp.message(CommandStart())
@dp.message(F.text == "❌ Bekor qilish")
async def start(m: Message, state: FSMContext, command: CommandObject | None = None):
    await state.clear()
    salom = f"Salom, {m.from_user.first_name}! 👋\n"
    await m.answer(salom + XUSH, reply_markup=MENU)
    arg = command.args.strip() if command and command.args else ""
    if arg and not arg.startswith("ref_"):
        await yubor(m, arg)


@dp.message(Command("admin"), is_admin)
async def panel(m: Message, state: FSMContext):
    await state.clear()
    n = sql("SELECT (SELECT COUNT(*) FROM kino) k, (SELECT COUNT(*) FROM kanal WHERE COALESCE(tur, 'kanal')='kanal') m, "
            "(SELECT COUNT(*) FROM baza) b, (SELECT nom FROM kanal WHERE post=1) e, "
            "(SELECT COUNT(*) FROM kanal WHERE tur='havola') h").fetchone()
    await m.answer(
        f"🛠 Admin panel\n\n🎬 Kinolar: {n['k']}\n📢 Majburiy kanallar: {n['m']}\n🔗 Majburiy havolalar: {n['h']}\n"
        f"🗄 Baza kanallar: {n['b']}{'' if n['b'] else ' ⚠️ ulanmagan'}\n"
        f"📣 E'lon kanali: {n['e'] or '⚠️ tanlanmagan'}\n\n"
        "/ban ID — bloklash\n/unban ID — blokdan chiqarish\n"
        "/zaxira — bazani yuklab olish\n/tiklash — bazani qaytarish", reply_markup=PANEL)


async def yubor(m: Message, kod: str):
    k = sql("SELECT * FROM kino WHERE kod=?", kod).fetchone()
    if not k:
        await m.answer(
            "Ushbu kodli film hali yuklanmagan. Marhamat, kinolar ro'yxatini ko'ring:",
            reply_markup=kb([[btn("🎞 Kodlar va treylerlar", url=trailer_url())]]))
        return
    sql("UPDATE kino SET korish=korish+1 WHERE kod=?", kod)
    r = sql("SELECT AVG(ball) a, COUNT(*) n FROM baho WHERE kod=?", kod).fetchone()
    reyting = f"{r['a']:.1f} ({r['n']} ta baho)" if r["n"] else "hali yo'q"
    janr = f"🎭 Janr: {k['janr']}\n" if k["janr"] else ""
    matn = (f"🎬 {k['nom']}\n\n{k['info']}\n\n{janr}🔢 Kod: {kod}\n"
            f"👁 Ko'rishlar: {k['korish'] + 1}\n⭐ Reyting: {reyting}")
    bot_nomi = (await m.bot.me()).username
    havola = f"https://t.me/{bot_nomi}?start={kod}"
    ulash = f"https://t.me/share/url?url={quote(havola)}&text={quote('🎬 ' + k['nom'])}"
    tugmalar = kb([
        [btn(f"{i}⭐", f"baho:{i}:{kod}") for i in range(1, 6)],
        [btn("❤️ Saqlash", f"save:{kod}"), btn("📤 Ulashish", url=ulash)]])
    if k["src_chat"] and k["src_msg"]:
        try:  # avval baza kanaldan to'liq nusxa
            await m.bot.copy_message(m.chat.id, k["src_chat"], k["src_msg"],
                                     caption=matn[:1000], reply_markup=tugmalar)
            return
        except Exception as e:
            print("Baza kanaldan olib bo'lmadi:", e)
    if k["file_id"]:
        await m.answer_video(k["file_id"], caption=matn[:1000], reply_markup=tugmalar)
    else:
        await m.answer("Kino vaqtincha mavjud emas.")


async def royxat(m: Message, sarlavha: str, qatorlar):
    if not qatorlar:
        await m.answer("Hozircha bo'sh.")
        return
    await m.answer(sarlavha, reply_markup=kb(
        [[btn(f"{q['kod']} — {q['nom'][:40]}", f"see:{q['kod']}")] for q in qatorlar]))


# ---------- JANRLAR ----------
def janrlar_royxati():
    q = sql("SELECT janr, COUNT(*) n FROM kino WHERE janr IS NOT NULL AND janr != '' "
            "GROUP BY janr ORDER BY n DESC").fetchall()
    if not q:
        return "Janrlar hozircha yo'q.", None
    return "🎭 Janrni tanlang:", kb([[btn(f"{x['janr']} ({x['n']})", f"jn:{x['janr']}:0")] for x in q])


@dp.callback_query(F.data == "jlist")
async def jlist(c: CallbackQuery):
    matn, tugmalar = janrlar_royxati()
    await c.message.edit_text(matn, reply_markup=tugmalar)
    await c.answer()


@dp.callback_query(F.data.startswith("jn:"))
async def janr_royxat(c: CallbackQuery):
    _, janr, bet = c.data.split(":", 2)
    bet = int(bet)
    q = sql("SELECT kod, nom FROM kino WHERE janr=? ORDER BY rowid DESC LIMIT 9 OFFSET ?",
            janr, bet * 8).fetchall()
    rows = [[btn(f"{x['kod']} — {x['nom'][:40]}", f"see:{x['kod']}")] for x in q[:8]]
    nav = ([btn("⬅️", f"jn:{janr}:{bet - 1}")] if bet else []) + \
          ([btn("➡️", f"jn:{janr}:{bet + 1}")] if len(q) > 8 else [])
    if nav:
        rows.append(nav)
    rows.append([btn("🔙 Janrlar", "jlist")])
    await c.message.edit_text(f"🎭 {janr}", reply_markup=kb(rows))
    await c.answer()


# ---------- FOYDALANUVCHI MENYUSI ----------
TUGMALAR = {"🔍 Qidirish", "🎭 Janrlar", "🎲 Tasodifiy", "🔥 Top", "🆕 Yangi", "⭐ Reyting",
            "❤️ Saqlanganlar", "👤 Hisobim", "✍️ Adminga yozish"}


@dp.message(F.text.in_(TUGMALAR))
async def menyu(m: Message, state: FSMContext):
    await state.clear()
    t, uid = m.text, m.from_user.id
    if t == "🔍 Qidirish":
        await m.answer("Film kodini yoki nomini yozing.", reply_markup=MENU)
    elif t == "🎭 Janrlar":
        matn, tugmalar = janrlar_royxati()
        await m.answer(matn, reply_markup=tugmalar)
    elif t == "🎲 Tasodifiy":
        k = sql("SELECT kod FROM kino ORDER BY RANDOM() LIMIT 1").fetchone()
        if k:
            await yubor(m, k["kod"])
        else:
            await m.answer("Hozircha kino yo'q.")
    elif t == "👤 Hisobim":
        s = sql("SELECT sana FROM users WHERE id=?", uid).fetchone()
        n = sql("SELECT COUNT(*) n FROM saqlangan WHERE user_id=?", uid).fetchone()["n"]
        taklif = sql("SELECT COUNT(*) n FROM users WHERE ref_by=?", uid).fetchone()["n"]
        bot_nomi = (await m.bot.me()).username
        await m.answer(f"🆔 {uid}\n📅 Ro'yxatdan o'tgan: {s['sana']}\n❤️ Saqlangan: {n}\n\n"
                       f"👥 Siz taklif qilganlar: {taklif}\n"
                       f"🔗 Taklif havolangiz:\nhttps://t.me/{bot_nomi}?start=ref_{uid}")
    elif t == "✍️ Adminga yozish":
        await state.set_state(S.murojaat)
        await m.answer("Xabaringizni yozing. Kino so'rashingiz ham mumkin.", reply_markup=BEKOR)
    else:
        q, p = {
            "🔥 Top": ("SELECT kod, nom FROM kino ORDER BY korish DESC LIMIT 10", ()),
            "🆕 Yangi": ("SELECT kod, nom FROM kino ORDER BY rowid DESC LIMIT 10", ()),
            "⭐ Reyting": ("SELECT kino.kod, nom FROM kino JOIN baho USING (kod) "
                          "GROUP BY kino.kod ORDER BY AVG(ball) DESC, COUNT(*) DESC LIMIT 10", ()),
            "❤️ Saqlanganlar": ("SELECT kino.kod, nom FROM saqlangan JOIN kino USING (kod) "
                                "WHERE user_id=? ORDER BY saqlangan.rowid DESC LIMIT 50", (uid,)),
        }[t]
        await royxat(m, t, sql(q, *p).fetchall())


@dp.message(S.murojaat)
async def murojaat(m: Message, state: FSMContext, bot: Bot):
    await state.clear()
    await bot.send_message(OWNER, f"✉️ Xabar. Foydalanuvchi ID: {m.from_user.id}\n"
                                  "Javob: /javob ID matn")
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
async def korish(c: CallbackQuery):
    await c.answer()
    await yubor(c.message, c.data[4:])


@dp.callback_query(F.data.startswith("baho:"))
async def baholash(c: CallbackQuery):
    _, ball, kod = c.data.split(":", 2)
    sql("INSERT OR REPLACE INTO baho VALUES (?,?,?)", c.from_user.id, kod, int(ball))
    await c.answer(f"Bahoyingiz: {ball}⭐")


@dp.callback_query(F.data.startswith("save:"))
async def saqlash(c: CallbackQuery):
    p = (c.from_user.id, c.data[5:])
    if sql("DELETE FROM saqlangan WHERE user_id=? AND kod=?", *p).rowcount:
        await c.answer("Saqlanganlardan olib tashlandi.")
    else:
        sql("INSERT INTO saqlangan VALUES (?,?)", *p)
        await c.answer("❤️ Saqlandi.")


# ---------- ADMIN: KINO QO'SHISH (bosqichma-bosqich) ----------
async def sorash(c: CallbackQuery, state: FSMContext, holat: State, matn: str):
    await state.set_state(holat)
    await c.message.answer(matn, reply_markup=BEKOR)
    await c.answer()


@dp.callback_query(F.data == "add", is_admin)
async def add(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.video,
                 "1/6. QISQA videoni yuboring (kanalga e'lon uchun, treyler kabi).")


@dp.message(S.video, F.video, is_admin)
async def add_video(m: Message, state: FSMContext):
    await state.update_data(qisqa=m.video.file_id)
    await state.set_state(S.toliq)
    await m.answer("2/6. Endi TO'LIQ kinoni yuboring (video ko'rinishida).\nBaza kanaldan forward qilsangiz, qayta yuklanmaydi.",
                   reply_markup=BEKOR)


@dp.message(S.toliq, F.video, is_admin)
async def add_toliq(m: Message, state: FSMContext, bot: Bot):
    fid, sc, sm = await video_manba(m, bot)
    await state.update_data(file_id=fid, src_chat=sc, src_msg=sm)
    await state.set_state(S.kod)
    n = sql("SELECT COALESCE(MAX(CAST(kod AS INTEGER)),0)+1 n FROM kino").fetchone()["n"]
    await m.answer(("✅ Baza kanalga bog'landi.\n" if sc else "ℹ️ Baza kanal ulanmagan, faqat file_id saqlanadi.\n")
                   + "3/6. Kodni tanlang yoki o'zingiz yozing.",
                   reply_markup=reply([str(n)], ["❌ Bekor qilish"]))


@dp.message(S.video, is_admin)
@dp.message(S.toliq, is_admin)
async def add_video_noto(m: Message):
    await m.answer("Iltimos, VIDEO yuboring (fayl emas). Bekor qilish: ❌ tugmasi.")


@dp.message(S.kod, F.text, is_admin)
async def add_kod(m: Message, state: FSMContext):
    kod = m.text.strip()
    if not (kod.isascii() and kod.isalnum() and len(kod) <= 20):
        await m.answer("Kod harf va raqamlardan iborat bo'lsin (20 tagacha).")
    elif sql("SELECT 1 FROM kino WHERE kod=?", kod).fetchone():
        await m.answer("Bu kod band. Boshqasini yozing.")
    else:
        await state.update_data(kod=kod)
        await state.set_state(S.nom)
        await m.answer("4/6. Kino nomini yozing.", reply_markup=BEKOR)


@dp.message(S.nom, F.text, is_admin)
async def add_nom(m: Message, state: FSMContext):
    await state.update_data(nom=m.text)
    await state.set_state(S.janr)
    qatorlar = [JANRLAR[i:i + 3] for i in range(0, len(JANRLAR), 3)]
    await m.answer("5/6. Janrni tanlang.", reply_markup=reply(*qatorlar, ["❌ Bekor qilish"]))


@dp.message(S.janr, F.text, is_admin)
async def add_janr(m: Message, state: FSMContext):
    await state.update_data(janr=m.text.replace(":", "").strip()[:20])
    await state.set_state(S.info)
    await m.answer("6/6. Ma'lumot yozing (chiqqan yili, davlati, tili, mazmuni).",
                   reply_markup=BEKOR)


async def video_manba(m: Message, bot: Bot):
    """To'liq video uchun (file_id, baza_chat, baza_msg).
    Baza kanaldan forward qilingan bo'lsa bog'laydi, aks holda baza kanalga nusxalaydi."""
    fid = m.video.file_id
    fo = getattr(m, "forward_origin", None)
    fchat = getattr(fo, "chat", None) if fo is not None else None
    if fchat is not None and sql("SELECT 1 FROM baza WHERE chat_id=?", fchat.id).fetchone():
        return fid, fchat.id, getattr(fo, "message_id", None)
    b = sql("SELECT chat_id FROM baza LIMIT 1").fetchone()
    if b:
        try:
            c = await bot.copy_message(b["chat_id"], m.chat.id, m.message_id)
            return fid, b["chat_id"], c.message_id
        except Exception as e:
            print("Baza kanalga nusxalab bo'lmadi:", e)
    return fid, None, None


async def e_lon(bot: Bot, kod: str, nom: str, info: str, qisqa, janr=None):
    """Qisqa videoni post kanalga kod bilan e'lon qiladi."""
    k = sql("SELECT nom FROM kanal WHERE post=1 LIMIT 1").fetchone()
    if not k:
        return "ℹ️ E'lon kanali tanlanmagan, shuning uchun qisqa video joylanmadi."
    if not qisqa:
        return "ℹ️ Qisqa video yo'q."
    try:
        bot_nomi = (await bot.get_me()).username
        j = f"🎭 Janr: {janr}\n" if janr else ""
        matn = (f"🎬 {nom}\n\n{info}\n\n{j}🔢 Kino kodi: {kod}\n\n"
                f"🤖 Kinoni olish uchun tugmani bosing yoki kodni @{bot_nomi} ga yuboring.")
        await bot.send_video(kanal_id(k["nom"]), qisqa, caption=matn[:1000], reply_markup=kb(
            [[btn("🎬 Kinoni olish", url=f"https://t.me/{bot_nomi}?start={kod}")]]))
        return f"📣 {k['nom']} kanaliga e'lon qilindi."
    except Exception as e:
        print("E'lon joylanmadi:", e)
        return "⚠️ Kanalga e'lon joylab bo'lmadi (bot kanalda post yozish huquqiga ega emasmi?)."


@dp.message(S.info, F.text, is_admin)
async def add_info(m: Message, state: FSMContext):
    d = await state.get_data()
    sql("INSERT OR REPLACE INTO kino (kod, file_id, nom, info, qisqa, janr, src_chat, src_msg) "
        "VALUES (?,?,?,?,?,?,?,?)",
        d["kod"], d["file_id"], d["nom"], m.text, d.get("qisqa"), d.get("janr"),
        d.get("src_chat"), d.get("src_msg"))
    await state.clear()
    xabar = await e_lon(m.bot, d["kod"], d["nom"], m.text, d.get("qisqa"), d.get("janr"))
    if d.get("src_chat") and d.get("src_msg"):  # baza kanaldagi postga izoh yozib qo'yamiz
        try:
            await m.bot.edit_message_caption(
                chat_id=d["src_chat"], message_id=d["src_msg"],
                caption=f"{d['kod']} | {d['nom']} | {m.text}"[:1000])
        except Exception:
            pass
    bot_nomi = (await m.bot.me()).username
    await m.answer(f"✅ Saqlandi. Kod: {d['kod']}\n🔗 https://t.me/{bot_nomi}?start={d['kod']}\n{xabar}",
                   reply_markup=MENU)
    await m.answer("🛠 Admin panel", reply_markup=PANEL)


# ---------- ADMIN: TAHRIRLASH ----------
@dp.callback_query(F.data.startswith("list:"), is_admin)
async def kinolar(c: CallbackQuery):
    bet = int(c.data[5:])
    q = sql("SELECT kod, nom FROM kino ORDER BY rowid DESC LIMIT 9 OFFSET ?", bet * 8).fetchall()
    rows = [[btn(f"{x['kod']} — {x['nom'][:40]}", f"kino:{x['kod']}")] for x in q[:8]]
    nav = ([btn("⬅️", f"list:{bet - 1}")] if bet else []) + \
          ([btn("➡️", f"list:{bet + 1}")] if len(q) > 8 else [])
    if nav:
        rows.append(nav)
    await c.message.answer("Kinoni tanlang:" if q else "Kino yo'q.", reply_markup=kb(rows))
    await c.answer()


@dp.callback_query(F.data.startswith("kino:"), is_admin)
async def bitta(c: CallbackQuery):
    kod = c.data[5:]
    k = sql("SELECT * FROM kino WHERE kod=?", kod).fetchone()
    if k:
        await c.message.answer(
            f"{k['nom']}\n{k['info']}\nKod: {kod}\nKo'rishlar: {k['korish']}"[:4000],
            reply_markup=kb([
                [btn("✏️ Nomi", f"edit:nom:{kod}"), btn("✏️ Ma'lumot", f"edit:info:{kod}")],
                [btn("🎭 Janr", f"edit:janr:{kod}")],
                [btn("🎞 Video", f"edit:file_id:{kod}"), btn("🗑 O'chirish", f"del:{kod}")]]))
    await c.answer()


@dp.callback_query(F.data.startswith("edit:"), is_admin)
async def tahrir(c: CallbackQuery, state: FSMContext):
    _, maydon, kod = c.data.split(":", 2)
    await state.update_data(maydon=maydon, kod=kod)
    await sorash(c, state, S.edit,
                 "Yangi videoni yuboring." if maydon == "file_id" else "Yangi matnni yuboring.")


@dp.message(S.edit, is_admin)
async def tahrir_saqla(m: Message, state: FSMContext, bot: Bot):
    d = await state.get_data()
    maydon = d["maydon"]
    if maydon not in ("nom", "info", "file_id", "janr"):
        return
    qiymat = (m.video.file_id if m.video else None) if maydon == "file_id" else m.text
    if maydon == "janr" and qiymat:
        qiymat = qiymat.replace(":", "").strip()[:20]
    if not qiymat:
        await m.answer("Noto'g'ri turdagi xabar, qayta yuboring.")
        return
    if maydon == "file_id":  # eski baza havolasi yangi videoga almashadi
        if not m.video:
            await m.answer("Video yuboring.")
            return
        fid, sc, sm = await video_manba(m, bot)
        sql("UPDATE kino SET file_id=?, src_chat=?, src_msg=? WHERE kod=?", fid, sc, sm, d["kod"])
    else:
        sql(f"UPDATE kino SET {maydon}=? WHERE kod=?", qiymat, d["kod"])
    await state.clear()
    await m.answer("✅ Yangilandi.", reply_markup=MENU)


@dp.callback_query(F.data.startswith("del:"), is_admin)
async def ochir_sorov(c: CallbackQuery):
    await c.message.answer("Rostdan o'chirilsinmi?",
                           reply_markup=kb([[btn("Ha, o'chirish", f"yes:{c.data[4:]}")]]))
    await c.answer()


@dp.callback_query(F.data.startswith("yes:"), is_admin)
async def ochir(c: CallbackQuery):
    for jadval in ("kino", "baho", "saqlangan"):
        sql(f"DELETE FROM {jadval} WHERE kod=?", c.data[4:])
    await c.message.edit_text("🗑 O'chirildi.")
    await c.answer()


# ---------- ADMIN: KANALLAR ----------
@dp.callback_query(F.data == "kadd", is_admin)
async def kadd(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.kanal,
                 "Avval botni kanalga admin qiling (maxfiy kanalda «Foydalanuvchilarni taklif qilish» huquqi bilan).\n\n"
                 "• Ochiq kanal: @username yuboring.\n"
                 "• Maxfiy kanal: shu kanaldan istalgan xabarni menga forward qiling yoki -100... ID yuboring.")


@dp.message(S.kanal, F.text, is_admin)
async def kanal_saqla(m: Message, state: FSMContext, bot: Bot):
    fo = getattr(m, "forward_origin", None)
    fchat = getattr(fo, "chat", None) if fo is not None else None
    t = (m.text or "").strip()
    if fchat is not None:
        ref = fchat.id
    elif t.lstrip("-").isdigit():
        ref = int(t)
    elif t.startswith("@"):
        ref = t
    else:
        await m.answer("@username yuboring yoki maxfiy kanaldan xabar forward qiling.")
        return
    try:
        chat = await bot.get_chat(ref)
        a = await bot.get_chat_member(chat.id, bot.id)
        ok = a.status in ("administrator", "creator")
    except Exception:
        ok = False
    if not ok:
        await m.answer("Bo'lmadi. Kanal manzilini va bot adminligini tekshiring.")
        return
    if chat.username:
        nom, havola = "@" + chat.username, None
    else:  # maxfiy kanal: taklif havolasi kerak
        nom = str(chat.id)
        havola = getattr(chat, "invite_link", None)
        if not havola:
            try:
                havola = (await bot.create_chat_invite_link(chat.id, name="Kino bot")).invite_link
            except Exception:
                await m.answer("Taklif havolasini yaratib bo'lmadi. Botga «Foydalanuvchilarni "
                               "taklif qilish» huquqini bering va qayta urinib ko'ring.")
                return
    sql("INSERT OR IGNORE INTO kanal (nom) VALUES (?)", nom)
    sql("UPDATE kanal SET havola=?, sarlavha=? WHERE nom=?", havola, chat.title, nom)
    await state.clear()
    await m.answer(f"✅ Kanal qo'shildi: {chat.title}", reply_markup=MENU)


@dp.callback_query(F.data == "klist", is_admin)
async def klist(c: CallbackQuery):
    q = sql("SELECT * FROM kanal").fetchall()
    rows = []
    for x in q:
        qator = [btn(f"🗑 {kanal_nomi(x)}"[:40], f"kdel:{x['nom']}")]
        if x["tur"] != "havola":
            qator.append(btn("✅ E'lon kanali" if x["post"] else "📣 E'lon shu yerga", f"kpost:{x['nom']}"))
        rows.append(qator)
    await c.message.answer(
        "🗑 o'chiradi.\n📣 qisqa videolar e'lon qilinadigan kanalni tanlaydi." if q else "Kanal yo'q.",
        reply_markup=kb(rows))
    await c.answer()


@dp.callback_query(F.data.startswith("kpost:"), is_admin)
async def kpost(c: CallbackQuery):
    sql("UPDATE kanal SET post=0")
    sql("UPDATE kanal SET post=1 WHERE nom=?", c.data[6:])
    await c.message.edit_text(f"✅ Endi qisqa videolar {c.data[6:]} kanaliga e'lon qilinadi.")
    await c.answer()


@dp.callback_query(F.data.startswith("kdel:"), is_admin)
async def kdel(c: CallbackQuery):
    sql("DELETE FROM kanal WHERE nom=?", c.data[5:])
    sql("DELETE FROM korgan WHERE nom=?", c.data[5:])
    await c.message.edit_text("✅ Olib tashlandi.")
    await c.answer()


# ---------- ADMIN: MAJBURIY HAVOLA (Instagram va h.k.) ----------
@dp.callback_query(F.data == "hadd", is_admin)
async def hadd(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.hnom,
                 "Tugma nomini yozing, masalan: 📸 Instagram\n\n"
                 "ℹ️ Telegram botlar Instagram obunasini tekshira olmaydi. Foydalanuvchi havolani "
                 "ochgandan keyingina davom etadi, lekin haqiqatan obuna bo'lganini bilib bo'lmaydi.")


@dp.message(S.hnom, F.text, is_admin)
async def hadd_nom(m: Message, state: FSMContext):
    await state.update_data(hnom=m.text.strip()[:30])
    await state.set_state(S.hurl)
    await m.answer("Havolani yuboring (https://instagram.com/...).")


@dp.message(S.hurl, F.text, is_admin)
async def hadd_url(m: Message, state: FSMContext):
    url = m.text.strip()
    if not url.startswith(("http://", "https://")):
        await m.answer("Havola https:// bilan boshlansin.")
        return
    d = await state.get_data()
    sql("INSERT INTO kanal (nom, post, havola, sarlavha, tur) VALUES (?, 0, ?, ?, 'havola')",
        f"link:{int(time.time())}", url, d["hnom"])
    await state.clear()
    await m.answer(f"✅ Havola qo'shildi: {d['hnom']}", reply_markup=MENU)


# ---------- ADMIN: ADMINLAR (faqat bosh admin) ----------
@dp.callback_query(F.data.in_({"aadd", "alist"}), F.from_user.id != OWNER)
async def ruxsat_yoq(c: CallbackQuery):
    await c.answer("Faqat bosh admin uchun.", show_alert=True)


@dp.callback_query(F.data == "aadd", is_admin)
async def aadd(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.admin, "Yangi adminning ID raqamini yuboring (👤 Hisobim bo'limida).")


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
    await c.message.answer("O'chirish uchun adminni bosing:" if q else "Qo'shimcha admin yo'q.",
                           reply_markup=kb([[btn(f"🗑 {x['id']}", f"adel:{x['id']}")] for x in q]))
    await c.answer()


@dp.callback_query(F.data.startswith("adel:"), F.from_user.id == OWNER)
async def adel(c: CallbackQuery):
    sql("DELETE FROM admins WHERE id=?", int(c.data[5:]))
    await c.message.edit_text("✅ Admin olib tashlandi.")
    await c.answer()


# ---------- ADMIN: BAZA KANAL (kinolar saqlanadigan joy) ----------
@dp.channel_post(F.video | F.document)
async def baza_post(m: Message, bot: Bot):
    if not sql("SELECT 1 FROM baza WHERE chat_id=?", m.chat.id).fetchone():
        return
    q = [x.strip() for x in (m.caption or "").split("|", 2)]
    if len(q) < 2 or not q[1] or not (q[0].isascii() and q[0].isalnum() and len(q[0]) <= 20):
        await bot.send_message(OWNER, "⚠️ Baza kanalga video joylandi, lekin izoh noto'g'ri.\n"
                                      "To'g'ri shakli: 101 | Kino nomi | Ma'lumot")
        return
    info = q[2] if len(q) > 2 else ""
    fid = m.video.file_id if m.video else None
    sql("INSERT INTO kino (kod, file_id, nom, info, src_chat, src_msg) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(kod) DO UPDATE SET file_id=excluded.file_id, nom=excluded.nom, "
        "info=excluded.info, src_chat=excluded.src_chat, src_msg=excluded.src_msg",
        q[0], fid, q[1], info, m.chat.id, m.message_id)
    await bot.send_message(OWNER, f"✅ Saqlandi: {q[0]} — {q[1]}")


@dp.callback_query(F.data == "badd", is_admin)
async def badd(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.baza,
                 "1) Kino saqlanadigan kanal oching, botni unga admin qiling.\n"
                 "2) Shu kanaldan istalgan xabarni menga forward qiling\n"
                 "(yoki @username / -100... ID yuboring).")


@dp.message(S.baza, is_admin)
async def baza_saqla(m: Message, state: FSMContext, bot: Bot):
    chat_id = None
    fo = getattr(m, "forward_origin", None)
    if fo is not None and getattr(fo, "chat", None) is not None:
        chat_id = fo.chat.id
    elif m.text:
        t = m.text.strip()
        try:
            chat_id = int(t) if t.lstrip("-").isdigit() else (await bot.get_chat(t)).id
        except Exception:
            chat_id = None
    if chat_id is None:
        await m.answer("Kanal topilmadi. Kanaldan xabar forward qiling yoki ID yuboring.")
        return
    try:
        a = await bot.get_chat_member(chat_id, bot.id)
        ok = a.status in ("administrator", "creator")
        nom = (await bot.get_chat(chat_id)).title or str(chat_id)
    except Exception:
        ok, nom = False, ""
    if not ok:
        await m.answer("Bot bu kanalda admin emas. Avval botni admin qiling.")
        return
    sql("INSERT OR REPLACE INTO baza VALUES (?, ?)", chat_id, nom)
    await state.clear()
    await m.answer(f"✅ Baza kanal qo'shildi: {nom}\n\nEndi shu kanalga video joylang, izohi:\n"
                   "101 | Kino nomi | Ma'lumot", reply_markup=MENU)


@dp.callback_query(F.data == "blist", is_admin)
async def blist(c: CallbackQuery):
    q = sql("SELECT chat_id, nom FROM baza").fetchall()
    await c.message.answer("O'chirish uchun kanalni bosing:" if q else "Baza kanal yo'q.",
                           reply_markup=kb([[btn(f"🗑 {x['nom']}", f"bdel:{x['chat_id']}")] for x in q]))
    await c.answer()


@dp.callback_query(F.data.startswith("bdel:"), is_admin)
async def bdel(c: CallbackQuery):
    sql("DELETE FROM baza WHERE chat_id=?", int(c.data[5:]))
    await c.message.edit_text("✅ Baza kanal olib tashlandi (kinolar saqlanib qoladi).")
    await c.answer()


# ---------- ADMIN: ZAXIRA VA TIKLASH ----------
def zaxira_fayli():
    yol = "zaxira.db"
    dst = sqlite3.connect(yol)
    with dst:
        db.backup(dst)
    dst.close()
    return yol


@dp.message(Command("zaxira"), is_admin)
async def zaxira(m: Message):
    await m.answer_document(FSInputFile(zaxira_fayli(), filename="kino.db"),
                            caption="🗄 Baza zaxirasi. Qaytarish: /tiklash")


@dp.message(Command("tiklash"), F.from_user.id == OWNER)
async def tiklash_sorov(m: Message, state: FSMContext):
    await state.set_state(S.tiklash)
    await m.answer("Zaxira faylini (kino.db) yuboring. Joriy baza almashtiriladi!", reply_markup=BEKOR)


@dp.message(S.tiklash, F.document, F.from_user.id == OWNER)
async def tiklash(m: Message, state: FSMContext, bot: Bot):
    try:
        await bot.download(m.document, destination="tiklash.db")
        src = sqlite3.connect("tiklash.db")
        n = src.execute("SELECT COUNT(*) FROM kino").fetchone()[0]
        with src:
            src.backup(db)
        src.close()
        init_db()
    except Exception as e:
        await m.answer(f"Fayl yaroqsiz yoki tiklab bo'lmadi: {e}")
        return
    await state.clear()
    await m.answer(f"✅ Baza tiklandi. Kinolar: {n}", reply_markup=MENU)


async def avto_zaxira(bot: Bot):
    """Har 24 soatda bazani adminga yuboradi: hosting o'chirib yuborsa ham yo'qolmaydi."""
    while True:
        await asyncio.sleep(24 * 3600)
        try:
            await bot.send_document(OWNER, FSInputFile(zaxira_fayli(), filename="kino.db"),
                                    caption="🗄 Kunlik zaxira. Qaytarish: /tiklash")
        except Exception as e:
            print("Zaxira yuborilmadi:", e)


# ---------- ADMIN: BLOKLASH ----------
@dp.message(Command("ban", "unban"), is_admin)
async def ban(m: Message, command: CommandObject):
    a = (command.args or "").strip()
    if not a.isdigit() or int(a) == OWNER:
        await m.answer(f"Shakli: /{command.command} 123456789")
        return
    if command.command == "ban":
        sql("INSERT OR IGNORE INTO banned VALUES (?)", int(a))
        await m.answer("🚫 Bloklandi.")
    else:
        sql("DELETE FROM banned WHERE id=?", int(a))
        await m.answer("✅ Blokdan chiqarildi.")


# ---------- ADMIN: STATISTIKA VA XABAR ----------
@dp.callback_query(F.data == "stat", is_admin)
async def statistika(c: CallbackQuery):
    s = sql("""SELECT (SELECT COUNT(*) FROM users) u,
        (SELECT COUNT(*) FROM users WHERE sana=CURRENT_DATE) b,
        (SELECT COUNT(*) FROM kino) k,
        (SELECT COALESCE(SUM(korish),0) FROM kino) v""").fetchone()
    top = sql("SELECT kod, nom, korish FROM kino ORDER BY korish DESC LIMIT 3").fetchall()
    top_matn = "\n".join(f"{i}. {t['nom']} ({t['kod']}): {t['korish']} ta" for i, t in enumerate(top, 1))
    await c.message.answer(f"📊 Foydalanuvchilar: {s['u']}\nBugun qo'shilgan: {s['b']}\n"
                           f"Kinolar: {s['k']}\nKo'rishlar: {s['v']}"
                           + (f"\n\n🔥 Eng ko'p ko'rilgan:\n{top_matn}" if top else ""))
    await c.answer()


@dp.callback_query(F.data == "xabar", is_admin)
async def xabar(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.xabar, "Hammaga yuboriladigan xabarni yuboring.")


@dp.message(S.xabar, is_admin)
async def tarqatish(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("⏳ Yuborilmoqda...", reply_markup=MENU)
    soni = 0
    for u in sql("SELECT id FROM users").fetchall():
        try:
            try:
                await m.copy_to(u["id"])
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
                await m.copy_to(u["id"])
            soni += 1
        except Exception:
            pass  # botni bloklaganlar
        await asyncio.sleep(0.05)
    await m.answer(f"✅ {soni} kishiga yuborildi.")


# ---------- INLINE QIDIRUV (@bot nom) ----------
@dp.inline_query()
async def inline_qidiruv(q: InlineQuery, bot: Bot):
    t = q.query.strip()
    topildi = qidir(t, 20) if t else sql(
        "SELECT kod, nom, janr FROM kino ORDER BY korish DESC LIMIT 20").fetchall()
    bot_nomi = (await bot.me()).username
    natija = []
    for r in topildi:
        havola = f"https://t.me/{bot_nomi}?start={r['kod']}"
        natija.append(InlineQueryResultArticle(
            id=r["kod"], title=r["nom"],
            description=f"Kod: {r['kod']}" + (f" • {r['janr']}" if r["janr"] else ""),
            input_message_content=InputTextMessageContent(
                message_text=f"🎬 {r['nom']}\n🔢 Kod: {r['kod']}\n\n👉 {havola}"),
            reply_markup=kb([[btn("🎬 Kinoni ko'rish", url=havola)]])))
    await q.answer(natija, cache_time=30, is_personal=False)


# ---------- KOD YOKI NOM (eng oxirida) ----------
@dp.message(F.text)
async def matn_qidir(m: Message):
    t = m.text.strip()
    if sql("SELECT 1 FROM kino WHERE kod=?", t).fetchone():
        await yubor(m, t)
        return
    topildi = [] if t.isdigit() else qidir(t)
    if topildi:
        await royxat(m, f"🔎 «{t}» bo'yicha topildi:", topildi)
    else:
        await yubor(m, t)


async def main():
    if not TOKEN or not OWNER:
        raise SystemExit("BOT_TOKEN va ADMIN_ID ni o'rnating")
    bot = Bot(TOKEN)
    zaxira_vazifa = asyncio.create_task(avto_zaxira(bot))  # noqa: F841 (havola saqlanadi)
    try:
        n = sql("SELECT COUNT(*) n FROM kino").fetchone()["n"]
        await bot.send_message(
            OWNER, f"✅ Bot ishga tushdi. Kinolar: {n}"
                   + ("\n⚠️ Baza bo'sh. Zaxira faylingiz bo'lsa /tiklash ni bosing." if n == 0 else ""))
    except Exception as e:
        print("Adminga xabar yuborilmadi:", e)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

