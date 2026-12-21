import asyncio
import os
import sqlite3

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, KeyboardButton, Message,
                           ReplyKeyboardMarkup)

TOKEN = os.getenv("BOT_TOKEN")
OWNER = int(os.getenv("ADMIN_ID", "0"))               # bosh admin (siz)
TRAILER = os.getenv("TRAILER", "https://t.me/treylerlar")

db = sqlite3.connect("kino.db")
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS kino (
    kod TEXT PRIMARY KEY, file_id TEXT, nom TEXT, info TEXT,
    korish INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, sana TEXT DEFAULT CURRENT_DATE);
CREATE TABLE IF NOT EXISTS baho (
    user_id INTEGER, kod TEXT, ball INTEGER, PRIMARY KEY (user_id, kod));
CREATE TABLE IF NOT EXISTS saqlangan (
    user_id INTEGER, kod TEXT, PRIMARY KEY (user_id, kod));
CREATE TABLE IF NOT EXISTS kanal (nom TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS admins (id INTEGER PRIMARY KEY);
""")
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


def reply(*rows):
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
        [KeyboardButton(text=t) for t in r] for r in rows])


MENU = reply(["🔍 Qidirish", "🎲 Tasodifiy"], ["🔥 Top", "🆕 Yangi"],
             ["⭐ Reyting", "❤️ Saqlanganlar"], ["👤 Hisobim", "✍️ Adminga yozish"])
BEKOR = reply(["❌ Bekor qilish"])
PANEL = kb([
    [btn("🎬 Kino qo'shish", "add"), btn("✏️ Tahrirlash", "list:0")],
    [btn("📢 Kanal qo'shish", "kadd"), btn("📝 Kanallar", "klist")],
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


# ---------- MAJBURIY OBUNA ----------
async def qolgan_kanallar(bot: Bot, uid: int):
    qolgan = []
    for k in sql("SELECT nom FROM kanal").fetchall():
        try:
            a = await bot.get_chat_member(k["nom"], uid)
            azo = a.is_member if a.status == "restricted" else a.status not in ("left", "kicked")
        except Exception as e:
            print(k["nom"], "tekshirilmadi (bot adminmi?):", e)
            azo = False
        if not azo:
            qolgan.append(k["nom"])
    return qolgan


async def tekshir(handler, event, data):
    sql("INSERT OR IGNORE INTO users (id) VALUES (?)", event.from_user.id)
    if is_admin(event) or (isinstance(event, CallbackQuery) and event.data == "check"):
        return await handler(event, data)
    qolgan = await qolgan_kanallar(data["bot"], event.from_user.id)
    if not qolgan:
        return await handler(event, data)
    rows = [[btn(f"📢 {n}", url=f"https://t.me/{n[1:]}")] for n in qolgan]
    rows.append([btn("✅ Tekshirish", "check")])
    matn = "Botdan foydalanish uchun avval kanallarga qo'shiling."
    if isinstance(event, CallbackQuery):
        await event.answer(matn, show_alert=True)
    else:
        await event.answer(matn, reply_markup=kb(rows))


dp.message.filter(F.chat.type == "private")
dp.message.middleware(tekshir)
dp.callback_query.middleware(tekshir)


@dp.callback_query(F.data == "check")
async def check(c: CallbackQuery, bot: Bot):
    if await qolgan_kanallar(bot, c.from_user.id):
        await c.answer("Hali hammasiga qo'shilmadingiz.", show_alert=True)
    else:
        await c.answer("Rahmat!")
        await c.message.answer(XUSH, reply_markup=MENU)


# ---------- UMUMIY ----------
@dp.message(CommandStart())
@dp.message(F.text == "❌ Bekor qilish")
async def start(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(XUSH, reply_markup=MENU)


@dp.message(Command("admin"), is_admin)
async def panel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("🛠 Admin panel", reply_markup=PANEL)


async def yubor(m: Message, kod: str):
    k = sql("SELECT * FROM kino WHERE kod=?", kod).fetchone()
    if not k:
        await m.answer(
            "Ushbu kodli film hali yuklanmagan. Marhamat, kinolar ro'yxatini ko'ring:",
            reply_markup=kb([[btn("🎞 Kodlar va treylerlar", url=TRAILER)]]))
        return
    sql("UPDATE kino SET korish=korish+1 WHERE kod=?", kod)
    r = sql("SELECT AVG(ball) a, COUNT(*) n FROM baho WHERE kod=?", kod).fetchone()
    reyting = f"{r['a']:.1f} ({r['n']} ta baho)" if r["n"] else "hali yo'q"
    matn = (f"🎬 {k['nom']}\n\n{k['info']}\n\n🔢 Kod: {kod}\n"
            f"👁 Ko'rishlar: {k['korish'] + 1}\n⭐ Reyting: {reyting}")
    await m.answer_video(k["file_id"], caption=matn[:1000], reply_markup=kb([
        [btn(f"{i}⭐", f"baho:{i}:{kod}") for i in range(1, 6)],
        [btn("❤️ Saqlash / o'chirish", f"save:{kod}")]]))


async def royxat(m: Message, sarlavha: str, qatorlar):
    if not qatorlar:
        await m.answer("Hozircha bo'sh.")
        return
    await m.answer(sarlavha, reply_markup=kb(
        [[btn(f"{q['kod']} — {q['nom'][:40]}", f"see:{q['kod']}")] for q in qatorlar]))


# ---------- FOYDALANUVCHI MENYUSI ----------
TUGMALAR = {"🔍 Qidirish", "🎲 Tasodifiy", "🔥 Top", "🆕 Yangi", "⭐ Reyting",
            "❤️ Saqlanganlar", "👤 Hisobim", "✍️ Adminga yozish"}


@dp.message(F.text.in_(TUGMALAR))
async def menyu(m: Message, state: FSMContext):
    await state.clear()
    t, uid = m.text, m.from_user.id
    if t == "🔍 Qidirish":
        await m.answer("Film kodini yoki nomini yozing.", reply_markup=MENU)
    elif t == "🎲 Tasodifiy":
        k = sql("SELECT kod FROM kino ORDER BY RANDOM() LIMIT 1").fetchone()
        if k:
            await yubor(m, k["kod"])
        else:
            await m.answer("Hozircha kino yo'q.")
    elif t == "👤 Hisobim":
        s = sql("SELECT sana FROM users WHERE id=?", uid).fetchone()
        n = sql("SELECT COUNT(*) n FROM saqlangan WHERE user_id=?", uid).fetchone()["n"]
        await m.answer(f"🆔 {uid}\n📅 Ro'yxatdan o'tgan: {s['sana']}\n❤️ Saqlangan: {n}")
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
                                "WHERE user_id=? LIMIT 50", (uid,)),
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
    await sorash(c, state, S.video, "1/4. Videoni yuboring.")


@dp.message(S.video, F.video, is_admin)
async def add_video(m: Message, state: FSMContext):
    await state.update_data(file_id=m.video.file_id)
    await state.set_state(S.kod)
    n = sql("SELECT COALESCE(MAX(CAST(kod AS INTEGER)),0)+1 n FROM kino").fetchone()["n"]
    await m.answer("2/4. Kodni tanlang yoki o'zingiz yozing.",
                   reply_markup=reply([str(n)], ["❌ Bekor qilish"]))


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
        await m.answer("3/4. Kino nomini yozing.", reply_markup=BEKOR)


@dp.message(S.nom, F.text, is_admin)
async def add_nom(m: Message, state: FSMContext):
    await state.update_data(nom=m.text)
    await state.set_state(S.info)
    await m.answer("4/4. Ma'lumot yozing (janr, yil, til).")


@dp.message(S.info, F.text, is_admin)
async def add_info(m: Message, state: FSMContext):
    d = await state.get_data()
    sql("INSERT OR REPLACE INTO kino (kod, file_id, nom, info) VALUES (?,?,?,?)",
        d["kod"], d["file_id"], d["nom"], m.text)
    await state.clear()
    await m.answer(f"✅ Saqlandi. Kod: {d['kod']}", reply_markup=MENU)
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
                [btn("🎞 Video", f"edit:file_id:{kod}"), btn("🗑 O'chirish", f"del:{kod}")]]))
    await c.answer()


@dp.callback_query(F.data.startswith("edit:"), is_admin)
async def tahrir(c: CallbackQuery, state: FSMContext):
    _, maydon, kod = c.data.split(":", 2)
    await state.update_data(maydon=maydon, kod=kod)
    await sorash(c, state, S.edit,
                 "Yangi videoni yuboring." if maydon == "file_id" else "Yangi matnni yuboring.")


@dp.message(S.edit, is_admin)
async def tahrir_saqla(m: Message, state: FSMContext):
    d = await state.get_data()
    maydon = d["maydon"]
    if maydon not in ("nom", "info", "file_id"):
        return
    qiymat = (m.video.file_id if m.video else None) if maydon == "file_id" else m.text
    if not qiymat:
        await m.answer("Noto'g'ri turdagi xabar, qayta yuboring.")
        return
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
                 "Avval botni kanalga admin qiling, keyin @username yuboring.")


@dp.message(S.kanal, F.text, is_admin)
async def kanal_saqla(m: Message, state: FSMContext, bot: Bot):
    nom = m.text.strip()
    try:
        a = await bot.get_chat_member(nom, bot.id)
        ok = nom.startswith("@") and a.status == "administrator"
    except Exception:
        ok = False
    if not ok:
        await m.answer("Bo'lmadi. @username to'g'riligini va bot adminligini tekshiring.")
        return
    sql("INSERT OR IGNORE INTO kanal VALUES (?)", nom)
    await state.clear()
    await m.answer("✅ Kanal qo'shildi.", reply_markup=MENU)


@dp.callback_query(F.data == "klist", is_admin)
async def klist(c: CallbackQuery):
    q = sql("SELECT nom FROM kanal").fetchall()
    await c.message.answer("O'chirish uchun kanalni bosing:" if q else "Kanal yo'q.",
                           reply_markup=kb([[btn(f"🗑 {x['nom']}", f"kdel:{x['nom']}")] for x in q]))
    await c.answer()


@dp.callback_query(F.data.startswith("kdel:"), is_admin)
async def kdel(c: CallbackQuery):
    sql("DELETE FROM kanal WHERE nom=?", c.data[5:])
    await c.message.edit_text("✅ Kanal olib tashlandi.")
    await c.answer()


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


# ---------- ADMIN: STATISTIKA VA XABAR ----------
@dp.callback_query(F.data == "stat", is_admin)
async def statistika(c: CallbackQuery):
    s = sql("""SELECT (SELECT COUNT(*) FROM users) u,
        (SELECT COUNT(*) FROM users WHERE sana=CURRENT_DATE) b,
        (SELECT COUNT(*) FROM kino) k,
        (SELECT COALESCE(SUM(korish),0) FROM kino) v""").fetchone()
    await c.message.answer(f"📊 Foydalanuvchilar: {s['u']}\nBugun qo'shilgan: {s['b']}\n"
                           f"Kinolar: {s['k']}\nKo'rishlar: {s['v']}")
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


# ---------- KOD YOKI NOM (eng oxirida) ----------
@dp.message(F.text)
async def matn_qidir(m: Message):
    t = m.text.strip()
    if sql("SELECT 1 FROM kino WHERE kod=?", t).fetchone():
        await yubor(m, t)
        return
    topildi = sql("SELECT kod, nom FROM kino WHERE nom LIKE ? LIMIT 10", f"%{t}%").fetchall()
    if topildi and not t.isdigit():
        await royxat(m, "Topildi:", topildi)
    else:
        await yubor(m, t)


async def main():
    if not TOKEN or not OWNER:
        raise SystemExit("BOT_TOKEN va ADMIN_ID ni o'rnating")
    await dp.start_polling(Bot(TOKEN))


if __name__ == "__main__":
    asyncio.run(main())
