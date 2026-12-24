import asyncio
import html
import os
import time
from contextlib import suppress

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
    Message,
)

import db
from keyboards import (
    ADMIN_PANEL,
    BEKOR,
    MENU,
    SKIP_BEKOR,
    admin_back_kb,
    admin_movie_kb,
    btn,
    janr_reply,
    kb,
    kino_card_kb,
    movie_item_label,
    pagination_row,
    reply,
)

TOKEN = os.getenv("BOT_TOKEN")
OWNER = int(os.getenv("ADMIN_ID", "0"))
TRAILER = os.getenv("TRAILER", "").strip()

BOT_USERNAME: str = ""
_SUB_CACHE: dict[int, float] = {}
_SUB_CACHE_TTL = 30.0
PAGE_SIZE = 8

XUSH = "Xush kelibsiz! 🎬 Film kodini yoki nomini yuboring."

db.init_db()
dp = Dispatcher()


async def get_bot_username(bot: Bot) -> str:
    global BOT_USERNAME
    if not BOT_USERNAME:
        BOT_USERNAME = (await bot.me()).username or ""
    return BOT_USERNAME


async def is_admin(event) -> bool:
    if not event.from_user:
        return False
    return db.is_admin_id(event.from_user.id, OWNER)


def clear_sub_cache(uid: int | None = None):
    if uid is None:
        _SUB_CACHE.clear()
    else:
        _SUB_CACHE.pop(uid, None)


def kanal_id(nom: str):
    return int(nom) if nom.lstrip("-").isdigit() else nom


def kanal_havola(k) -> str | None:
    if k["havola"]:
        return k["havola"]
    return f"https://t.me/{k['nom'][1:]}" if k["nom"].startswith("@") else None


def kanal_nomi(k) -> str:
    return k["sarlavha"] or k["nom"]


def trailer_url() -> str:
    if TRAILER:
        return TRAILER
    k = db.query_one("SELECT * FROM kanal WHERE COALESCE(tur, 'kanal')='kanal' ORDER BY post DESC LIMIT 1")
    return (kanal_havola(k) if k else None) or "https://t.me/telegram"


def start_kodi(event) -> str:
    if isinstance(event, Message) and event.text and event.text.startswith("/start "):
        return event.text.split(maxsplit=1)[1].strip()[:40]
    return ""


def parse_start_arg(arg: str) -> tuple[str | None, int | None]:
    """'/start' argumentidan (kino_kodi, ref_by) ajratadi.
    Qo'llab-quvvatlaydi: 'ref_123', '101_r123', '101'."""
    arg = (arg or "").strip()
    if not arg:
        return None, None
    if arg.startswith("ref_"):
        rid = arg[4:]
        return None, (int(rid) if rid.isdigit() else None)
    if "_r" in arg:
        kod_part, rid_part = arg.rsplit("_r", 1)
        if rid_part.isdigit():
            return (kod_part or None), int(rid_part)
    return arg, None


async def safe_edit_text(msg: Message, text: str, reply_markup=None):
    try:
        await msg.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e).lower():
            raise


async def safe_edit_caption(msg: Message, caption: str, reply_markup=None):
    try:
        await msg.edit_caption(caption=caption[:1000], reply_markup=reply_markup)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e).lower():
            raise


def format_kino_caption(k, kod: str, inc_view: int = 0) -> str:
    avg, n = db.kino_reyting(kod)
    reyting = f"{avg:.1f} ({n} ta baho)" if n else "hali yo'q"
    janr = f"🎭 Janr: {k['janr']}\n" if k["janr"] else ""
    info = (k["info"] or "").strip()
    info_block = f"\n\n{info}" if info else ""
    views = (k["korish"] or 0) + inc_view
    return (
        f"🎬 {k['nom']}{info_block}\n\n"
        f"{janr}🔢 Kod: {kod}\n"
        f"👁 Ko'rishlar: {views}\n"
        f"⭐ Reyting: {reyting}"
    )[:1000]


def admin_panel_text() -> str:
    n = db.query_one(
        """SELECT
            (SELECT COUNT(*) FROM kino) AS k,
            (SELECT COUNT(*) FROM kanal WHERE COALESCE(tur, 'kanal')='kanal') AS m,
            (SELECT COUNT(*) FROM kanal WHERE tur='havola') AS h,
            (SELECT COUNT(*) FROM baza) AS b,
            (SELECT nom FROM kanal WHERE post=1 LIMIT 1) AS e,
            (SELECT COUNT(*) FROM users) AS u,
            (SELECT COUNT(*) FROM users WHERE COALESCE(is_active, 1)=1) AS ua,
            (SELECT COUNT(*) FROM banned) AS bn"""
    )
    return (
        "🛠 Admin panel\n\n"
        f"🎬 Kinolar: {n['k']}\n"
        f"👥 Foydalanuvchilar: {n['u']} (faol: {n['ua']}, blok: {n['bn']})\n"
        f"📢 Majburiy kanallar: {n['m']} | 🔗 Havolalar: {n['h']}\n"
        f"🗄 Baza kanallar: {n['b']}{'' if n['b'] else ' ⚠️ ulanmagan'}\n"
        f"📣 E'lon kanali: {n['e'] or '⚠️ tanlanmagan'}"
    )


async def send_admin_panel(target: Message | CallbackQuery):
    text = admin_panel_text()
    if isinstance(target, CallbackQuery):
        with suppress(Exception):
            await target.message.edit_text(text, reply_markup=ADMIN_PANEL)
            return
        await target.message.answer(text, reply_markup=ADMIN_PANEL)
    else:
        await target.answer(text, reply_markup=ADMIN_PANEL)


class S(StatesGroup):
    video = State()
    toliq = State()
    kod = State()
    nom = State()
    janr = State()
    info = State()
    preview = State()
    edit = State()
    kanal = State()
    admin = State()
    xabar = State()
    xabar_confirm = State()
    murojaat = State()
    javob = State()
    baza = State()
    tiklash = State()
    hnom = State()
    hurl = State()
    afind = State()
    ban_input = State()


# ---------- MAJBURIY OBUNA ----------
async def _check_one_channel(bot: Bot, k, uid: int):
    cid = k["chat_id"] if "chat_id" in k.keys() and k["chat_id"] else None
    # 1) Agar zayavka yuborgan bo'lsa (bot tasdiqlamaydi) darhol ruxsat beramiz
    if db.has_zayavka(uid, k["nom"], cid):
        return None
    # 2) Zayavkasi bo'lmasa ham kanal a'zoligini tekshiramiz (eski/yangi username uchun chat_id ustuvor)
    target = cid if cid is not None else kanal_id(k["nom"])
    try:
        a = await bot.get_chat_member(target, uid)
        azo = a.is_member if a.status == "restricted" else a.status not in ("left", "kicked")
        return None if azo else k
    except Exception as e:
        print("[OGOHLANTIRISH]", k["nom"], "tekshirilmadi (kanal almashgan yoki bot admin emas):", e)
        return None


@dp.chat_join_request()
async def on_join_request(r):
    """Foydalanuvchi zayavka kanalga so'rov yuborganda saqlab qo'yamiz (avtomatik tasdiqlanmaydi)."""
    uid = r.from_user.id
    cid = r.chat.id
    chat_key = str(cid)
    uname_key = f"@{r.chat.username}" if r.chat.username else None

    rows = db.query_all(
        "SELECT nom, chat_id FROM kanal WHERE COALESCE(tur, 'kanal')='kanal' AND (chat_id=? OR nom=? OR nom=?)",
        cid, chat_key, uname_key or "",
    )
    if not rows:
        return
    for row in rows:
        # Agar kanal username almashgan bo'lsa yoki chat_id bo'sh bo'lsa, yangilab qo'yamiz
        if row["chat_id"] != cid:
            db.execute("UPDATE kanal SET chat_id=? WHERE nom=?", cid, row["nom"])
        db.add_zayavka(uid, row["nom"], cid)
    clear_sub_cache(uid)


async def qolgan_kanallar(bot: Bot, uid: int):
    kanallar = db.query_all("SELECT * FROM kanal WHERE COALESCE(tur, 'kanal')='kanal'")
    if not kanallar:
        return []
    res = await asyncio.gather(*(_check_one_channel(bot, k, uid) for k in kanallar))
    return [k for k in res if k is not None]


def qolgan_havolalar(uid: int):
    return db.query_all(
        "SELECT * FROM kanal WHERE tur='havola' AND nom NOT IN "
        "(SELECT nom FROM korgan WHERE user_id=?)",
        uid,
    )


async def tekshir(handler, event, data):
    if not event.from_user:
        return await handler(event, data)
    uid = event.from_user.id
    kod0 = start_kodi(event)
    _, parsed_ref = parse_start_arg(kod0)
    ref_by = parsed_ref if parsed_ref and parsed_ref != uid else None
    db.upsert_user(uid, event.from_user.first_name, event.from_user.username, ref_by=ref_by)

    admin_flag = db.is_admin_id(uid, OWNER)
    if not admin_flag and db.is_banned(uid):
        if isinstance(event, CallbackQuery):
            await event.answer("Siz bloklangansiz.", show_alert=True)
        return

    if admin_flag:
        return await handler(event, data)

    if isinstance(event, CallbackQuery) and (event.data or "").startswith(("check", "lnk:")):
        return await handler(event, data)

    now = time.monotonic()
    cached_until = _SUB_CACHE.get(uid, 0.0)
    if cached_until > now:
        return await handler(event, data)

    qolgan = await qolgan_kanallar(data["bot"], uid)
    havolalar = qolgan_havolalar(uid)
    if not qolgan and not havolalar:
        _SUB_CACHE[uid] = now + _SUB_CACHE_TTL
        return await handler(event, data)

    rows = [[btn(f"📢 {kanal_nomi(k)}", url=kanal_havola(k))] for k in qolgan if kanal_havola(k)]
    rows += [[btn(f"🔗 {k['sarlavha']}", f"lnk:{k['nom']}")] for k in havolalar]
    rows.append([btn("✅ Tekshirish", f"check:{kod0}")])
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
    uid = c.from_user.id
    clear_sub_cache(uid)
    if await qolgan_kanallar(bot, uid):
        await c.answer("Hali hamma kanalga qo'shilmadingiz.", show_alert=True)
    elif qolgan_havolalar(uid):
        await c.answer("Avval 🔗 tugmalarni bosib, havolalarni oching.", show_alert=True)
    else:
        _SUB_CACHE[uid] = time.monotonic() + _SUB_CACHE_TTL
        await c.answer("Rahmat! Obuna tasdiqlandi.")
        await c.message.answer(XUSH, reply_markup=MENU)
        kod, _ = parse_start_arg(c.data.partition(":")[2])
        if kod:
            await yubor(c.message, kod, uid=uid)


@dp.callback_query(F.data.startswith("lnk:"))
async def havola_och(c: CallbackQuery):
    nom = c.data[4:]
    k = db.query_one("SELECT * FROM kanal WHERE nom=? AND tur='havola'", nom)
    if not k:
        await c.answer("Havola topilmadi.", show_alert=True)
        return
    db.execute("INSERT OR IGNORE INTO korgan (user_id, nom) VALUES (?, ?)", c.from_user.id, nom)
    clear_sub_cache(c.from_user.id)
    await c.message.answer(
        f"👇 {k['sarlavha']} sahifasiga o'ting, so'ng «✅ Tekshirish»ni bosing.",
        reply_markup=kb([[btn(f"🔗 {k['sarlavha']}", url=k["havola"])]]),
    )
    await c.answer()


# ---------- UMUMIY ----------
@dp.message(CommandStart())
@dp.message(F.text == "❌ Bekor qilish")
async def start(m: Message, state: FSMContext, command: CommandObject | None = None):
    await state.clear()
    salom = f"Salom, {m.from_user.first_name}! 👋\n"
    await m.answer(salom + XUSH, reply_markup=MENU)
    arg = command.args.strip() if command and command.args else ""
    kod, _ = parse_start_arg(arg)
    if kod:
        await yubor(m, kod, uid=m.from_user.id)


@dp.message(Command("help"))
@dp.message(F.text == "ℹ️ Yordam")
async def yordam(m: Message, bot: Bot):
    bn = await get_bot_username(bot)
    await m.answer(
        "ℹ️ Botdan foydalanish qo'llanmasi:\n\n"
        "• 🔢 **Kod bilan:** film kodini yuboring (masalan: `101`).\n"
        "• 🔎 **Nom bilan:** kino nomini lotin yoki kirill alifbosida yozing.\n"
        "• 🎭 **Janrlar:** janr bo'yicha filmlarni ko'ring.\n"
        f"• 💬 **Inline qidiruv:** istalgan chatda `@{bn} kino nomi` deb yozing.\n"
        "• ❤️ **Saqlash va baholash:** kino ostidagi tugmalar orqali.\n"
        "• ✍️ **Kino so'rash:** «Adminga yozish» tugmasidan foydalaning.",
        parse_mode="Markdown",
        reply_markup=MENU,
    )


@dp.callback_query(F.data == "home")
async def go_home(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await c.message.answer(XUSH, reply_markup=MENU)
    await c.answer()


@dp.message(Command("admin"), is_admin)
async def panel(m: Message, state: FSMContext):
    await state.clear()
    await send_admin_panel(m)


@dp.callback_query(F.data == "ap:home", is_admin)
async def panel_cb(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await send_admin_panel(c)
    await c.answer()


@dp.callback_query(F.data == "to_user_menu", is_admin)
async def to_user_menu(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await c.message.answer(XUSH, reply_markup=MENU)
    await c.answer()


async def yubor(m: Message, kod: str, uid: int | None = None):
    viewer_id = uid if uid is not None else m.chat.id
    k = db.query_one("SELECT * FROM kino WHERE kod=?", kod)
    if not k:
        await m.answer(
            "😔 Ushbu kodli film hali yuklanmagan.\n"
            "Kino nomini yozib qidirishingiz yoki adminga so'rov yuborishingiz mumkin:",
            reply_markup=kb([
                [btn("🎞 Kodlar va treylerlar", url=trailer_url())],
                [btn("✍️ Bu kinoni so'rash", "req_movie")],
            ]),
        )
        return

    db.execute("UPDATE kino SET korish = COALESCE(korish, 0) + 1 WHERE kod=?", kod)
    matn = format_kino_caption(k, kod, inc_view=0)
    saved = db.is_saved(viewer_id, kod)
    b_row = db.query_one("SELECT ball FROM baho WHERE user_id=? AND kod=?", viewer_id, kod)
    user_ball = int(b_row["ball"]) if b_row else 0
    bn = await get_bot_username(m.bot)
    tugmalar = kino_card_kb(
        kod=kod,
        nom=k["nom"] or kod,
        bot_username=bn,
        saved=saved,
        user_ball=user_ball,
        has_genre=bool(k["janr"]),
        sharer_id=viewer_id,
    )

    if k["src_chat"] and k["src_msg"]:
        try:
            await m.bot.copy_message(
                m.chat.id, k["src_chat"], k["src_msg"], caption=matn, reply_markup=tugmalar
            )
            return
        except Exception as e:
            print("Baza kanaldan olib bo'lmadi:", e)

    if k["file_id"]:
        ftype = (k["file_type"] if "file_type" in k.keys() else None) or "video"
        if ftype == "document":
            await m.answer_document(k["file_id"], caption=matn, reply_markup=tugmalar)
        else:
            await m.answer_video(k["file_id"], caption=matn, reply_markup=tugmalar)
    else:
        await m.answer("Kino vaqtincha mavjud emas.")


# ---------- RO'YXATLAR VA SAHIFALASH ----------
def build_user_list(tur: str, uid: int, page: int):
    offset = page * PAGE_SIZE
    limit = PAGE_SIZE + 1
    titles = {
        "top": "🔥 Eng ko'p ko'rilganlar",
        "new": "🆕 Yangi qo'shilganlar",
        "rate": "⭐ Eng yuqori reyting",
        "saved": "❤️ Saqlangan kinolar",
    }
    if tur == "top":
        rows = db.query_all(
            """SELECT k.kod, k.nom, k.korish, COALESCE(AVG(b.ball), 0) AS avg_ball
               FROM kino k LEFT JOIN baho b ON b.kod = k.kod
               GROUP BY k.kod ORDER BY k.korish DESC, k.rowid DESC LIMIT ? OFFSET ?""",
            limit, offset,
        )
    elif tur == "new":
        rows = db.query_all(
            """SELECT k.kod, k.nom, k.korish, COALESCE(AVG(b.ball), 0) AS avg_ball
               FROM kino k LEFT JOIN baho b ON b.kod = k.kod
               GROUP BY k.kod ORDER BY k.rowid DESC LIMIT ? OFFSET ?""",
            limit, offset,
        )
    elif tur == "rate":
        rows = db.query_all(
            """SELECT k.kod, k.nom, k.korish, AVG(b.ball) AS avg_ball, COUNT(b.ball) AS cnt
               FROM kino k JOIN baho b ON b.kod = k.kod
               GROUP BY k.kod ORDER BY avg_ball DESC, cnt DESC LIMIT ? OFFSET ?""",
            limit, offset,
        )
    else:  # saved
        rows = db.query_all(
            """SELECT k.kod, k.nom, k.korish, COALESCE(AVG(b.ball), 0) AS avg_ball
               FROM saqlangan s JOIN kino k ON k.kod = s.kod
               LEFT JOIN baho b ON b.kod = k.kod
               WHERE s.user_id=? GROUP BY k.kod ORDER BY MAX(s.rowid) DESC LIMIT ? OFFSET ?""",
            uid, limit, offset,
        )
    if not rows:
        return titles.get(tur, "Ro'yxat"), None
    has_next = len(rows) > PAGE_SIZE
    buttons = [[btn(movie_item_label(r), f"see:{r['kod']}")] for r in rows[:PAGE_SIZE]]
    nav = pagination_row(f"ul:{tur}", page, has_next)
    if nav:
        buttons.append(nav)
    sarlavha = f"{titles.get(tur, 'Ro’yxat')} (sahifa {page + 1})"
    return sarlavha, kb(buttons)


@dp.callback_query(F.data.startswith("ul:"))
async def user_list_cb(c: CallbackQuery):
    _, tur, page_s = c.data.split(":", 2)
    sarlavha, markup = build_user_list(tur, c.from_user.id, int(page_s))
    if not markup:
        await c.answer("Boshqa kino yo'q.", show_alert=True)
        return
    await safe_edit_text(c.message, sarlavha, reply_markup=markup)
    await c.answer()


# ---------- JANRLAR ----------
def janrlar_royxati():
    q = db.query_all(
        "SELECT janr, COUNT(*) n FROM kino WHERE janr IS NOT NULL AND janr != '' "
        "GROUP BY janr ORDER BY n DESC"
    )
    if not q:
        return "Janrlar hozircha yo'q.", None
    rows = []
    for i in range(0, len(q), 2):
        rows.append([btn(f"{x['janr']} ({x['n']})", f"jn:{x['janr']}:0") for x in q[i:i + 2]])
    return "🎭 Janrni tanlang:", kb(rows)


@dp.callback_query(F.data == "jlist")
async def jlist(c: CallbackQuery):
    matn, tugmalar = janrlar_royxati()
    await safe_edit_text(c.message, matn, reply_markup=tugmalar)
    await c.answer()


@dp.callback_query(F.data.startswith("jn:"))
async def janr_royxat(c: CallbackQuery):
    _, janr, bet_s = c.data.split(":", 2)
    bet = int(bet_s)
    q = db.query_all(
        """SELECT k.kod, k.nom, k.korish, COALESCE(AVG(b.ball), 0) AS avg_ball
           FROM kino k LEFT JOIN baho b ON b.kod = k.kod
           WHERE k.janr=? GROUP BY k.kod ORDER BY k.rowid DESC LIMIT ? OFFSET ?""",
        janr, PAGE_SIZE + 1, bet * PAGE_SIZE,
    )
    rows = [[btn(movie_item_label(x), f"see:{x['kod']}")] for x in q[:PAGE_SIZE]]
    nav = pagination_row(f"jn:{janr}", bet, len(q) > PAGE_SIZE)
    if nav:
        rows.append(nav)
    rows.append([btn("🔙 Janrlar", "jlist")])
    await safe_edit_text(c.message, f"🎭 {janr} (sahifa {bet + 1})", reply_markup=kb(rows))
    await c.answer()


@dp.callback_query(F.data.startswith("sim:"))
async def similar_movies(c: CallbackQuery):
    kod = c.data[4:]
    k = db.query_one("SELECT janr, nom FROM kino WHERE kod=?", kod)
    if not k or not k["janr"]:
        await c.answer("O'xshash kinolar topilmadi.", show_alert=True)
        return
    q = db.query_all(
        """SELECT k.kod, k.nom, k.korish, COALESCE(AVG(b.ball), 0) AS avg_ball
           FROM kino k LEFT JOIN baho b ON b.kod = k.kod
           WHERE k.janr=? AND k.kod!=? GROUP BY k.kod ORDER BY k.korish DESC LIMIT 8""",
        k["janr"], kod,
    )
    if not q:
        await c.answer("Bu janrda boshqa kino yo'q.", show_alert=True)
        return
    rows = [[btn(movie_item_label(x), f"see:{x['kod']}")] for x in q]
    await c.message.answer(f"🎭 «{k['janr']}» janridagi boshqa kinolar:", reply_markup=kb(rows))
    await c.answer()


# ---------- FOYDALANUVCHI MENYUSI ----------
TUGMALAR = {
    "🔍 Qidirish", "🎭 Janrlar", "🎲 Tasodifiy", "🔥 Top", "🆕 Yangi",
    "⭐ Reyting", "❤️ Saqlanganlar", "👤 Hisobim", "✍️ Adminga yozish",
}


@dp.message(F.text.in_(TUGMALAR))
async def menyu(m: Message, state: FSMContext):
    await state.clear()
    t, uid = m.text, m.from_user.id
    if t == "🔍 Qidirish":
        await m.answer("Film kodini yoki nomini yozing (lotin yoki kirillda).", reply_markup=MENU)
    elif t == "🎭 Janrlar":
        matn, tugmalar = janrlar_royxati()
        await m.answer(matn, reply_markup=tugmalar)
    elif t == "🎲 Tasodifiy":
        k = db.query_one("SELECT kod FROM kino ORDER BY RANDOM() LIMIT 1")
        if k:
            await yubor(m, k["kod"], uid=uid)
        else:
            await m.answer("Hozircha kino yo'q.")
    elif t == "👤 Hisobim":
        s = db.query_one("SELECT sana FROM users WHERE id=?", uid)
        n = db.query_one("SELECT COUNT(*) n FROM saqlangan WHERE user_id=?", uid)["n"]
        taklif = db.query_one("SELECT COUNT(*) n FROM users WHERE ref_by=?", uid)["n"]
        b_cnt = db.query_one("SELECT COUNT(*) n FROM baho WHERE user_id=?", uid)["n"]
        bn = await get_bot_username(m.bot)
        await m.answer(
            f"👤 Profilingiz\n\n"
            f"🆔 ID: `{uid}`\n"
            f"📅 Ro'yxatdan o'tgan: {s['sana'] if s else '-'}\n"
            f"❤️ Saqlangan kinolar: {n}\n"
            f"⭐ Berilgan baholar: {b_cnt}\n"
            f"👥 Siz taklif qilganlar: {taklif}\n\n"
            f"🔗 Taklif havolangiz:\nhttps://t.me/{bn}?start=ref_{uid}",
            parse_mode="Markdown",
        )
    elif t == "✍️ Adminga yozish":
        await state.set_state(S.murojaat)
        await m.answer("Xabaringizni yozing (matn, rasm yoki kino so'rovi bo'lishi mumkin).", reply_markup=BEKOR)
    else:
        tur_map = {
            "🔥 Top": "top",
            "🆕 Yangi": "new",
            "⭐ Reyting": "rate",
            "❤️ Saqlanganlar": "saved",
        }
        sarlavha, markup = build_user_list(tur_map[t], uid, 0)
        if not markup:
            await m.answer("Hozircha bo'sh.")
        else:
            await m.answer(sarlavha, reply_markup=markup)


@dp.callback_query(F.data == "req_movie")
async def req_movie_cb(c: CallbackQuery, state: FSMContext):
    await state.set_state(S.murojaat)
    await c.message.answer("Qaysi kinoni qidiryapsiz? Nomi (va iloji bo'lsa yili) ni yozing:", reply_markup=BEKOR)
    await c.answer()


@dp.message(S.murojaat)
async def murojaat(m: Message, state: FSMContext, bot: Bot):
    await state.clear()
    u = m.from_user
    un = f"@{u.username}" if u.username else "username yo'q"
    header = (
        f"✉️ Yangi murojaat\n"
        f"👤 {u.full_name} ({un})\n"
        f"🆔 ID: `{u.id}`"
    )
    markup = kb([
        [btn("↩️ Javob berish", f"reply:{u.id}"), btn("🚫 Bloklash", f"qban:{u.id}")],
    ])
    await bot.send_message(OWNER, header, parse_mode="Markdown", reply_markup=markup)
    await m.copy_to(OWNER)
    await m.answer("✅ Xabaringiz adminga yuborildi. Javobni shu yerda kutishingiz mumkin.", reply_markup=MENU)


@dp.callback_query(F.data.startswith("reply:"), is_admin)
async def admin_reply_start(c: CallbackQuery, state: FSMContext):
    uid = int(c.data[6:])
    await state.set_state(S.javob)
    await state.update_data(target_uid=uid)
    await c.message.answer(f"Foydalanuvchi `{uid}` ga javob xabaringizni yozing:", parse_mode="Markdown", reply_markup=BEKOR)
    await c.answer()


@dp.message(S.javob, is_admin)
async def admin_reply_send(m: Message, state: FSMContext, bot: Bot):
    d = await state.get_data()
    uid = d["target_uid"]
    await state.clear()
    try:
        await bot.send_message(uid, "👤 Admin javobi:")
        await m.copy_to(uid)
        await m.answer(f"✅ Foydalanuvchi {uid} ga yuborildi.", reply_markup=admin_back_kb())
    except Exception as e:
        await m.answer(f"⚠️ Yuborib bo'lmadi: {e}", reply_markup=admin_back_kb())


@dp.callback_query(F.data.startswith("qban:"), is_admin)
async def admin_quick_ban(c: CallbackQuery):
    uid = int(c.data[5:])
    if uid == OWNER:
        await c.answer("Bosh adminni bloklab bo'lmaydi.", show_alert=True)
        return
    if db.is_banned(uid):
        db.execute("DELETE FROM banned WHERE id=?", uid)
        await c.answer("✅ Blokdan chiqarildi.", show_alert=True)
    else:
        db.execute("INSERT OR IGNORE INTO banned (id) VALUES (?)", uid)
        await c.answer("🚫 Bloklandi.", show_alert=True)


@dp.message(Command("javob"), is_admin)
async def javob_cmd(m: Message, bot: Bot):
    q = (m.text or "").split(maxsplit=2)
    if len(q) < 3 or not q[1].isdigit():
        await m.answer("Shakli: /javob ID matn")
        return
    try:
        await bot.send_message(int(q[1]), f"👤 Admin javobi:\n{q[2]}")
        await m.answer("✅ Yuborildi.")
    except Exception:
        await m.answer("Yuborilmadi. Foydalanuvchi botni bloklagan bo'lishi mumkin.")


@dp.callback_query(F.data.startswith("see:"))
async def korish(c: CallbackQuery):
    await c.answer()
    await yubor(c.message, c.data[4:], uid=c.from_user.id)


@dp.callback_query(F.data.startswith("baho:"))
async def baholash(c: CallbackQuery):
    _, ball_s, kod = c.data.split(":", 2)
    ball = int(ball_s)
    k = db.query_one("SELECT * FROM kino WHERE kod=?", kod)
    if not k:
        await c.answer("Kino topilmadi.", show_alert=True)
        return
    db.execute("INSERT OR REPLACE INTO baho (user_id, kod, ball) VALUES (?,?,?)", c.from_user.id, kod, ball)
    bn = await get_bot_username(c.bot)
    caption = format_kino_caption(k, kod, inc_view=0)
    markup = kino_card_kb(
        kod=kod,
        nom=k["nom"] or kod,
        bot_username=bn,
        saved=db.is_saved(c.from_user.id, kod),
        user_ball=ball,
        has_genre=bool(k["janr"]),
        sharer_id=c.from_user.id,
    )
    with suppress(Exception):
        await safe_edit_caption(c.message, caption, reply_markup=markup)
    await c.answer(f"Bahoyingiz qabul qilindi: {ball}⭐")


@dp.callback_query(F.data.startswith("save:"))
async def saqlash(c: CallbackQuery):
    kod = c.data[5:]
    uid = c.from_user.id
    k = db.query_one("SELECT * FROM kino WHERE kod=?", kod)
    if not k:
        await c.answer("Kino topilmadi.", show_alert=True)
        return
    if db.execute("DELETE FROM saqlangan WHERE user_id=? AND kod=?", uid, kod):
        saved = False
        msg = "Saqlanganlardan olib tashlandi."
    else:
        db.execute("INSERT INTO saqlangan (user_id, kod) VALUES (?,?)", uid, kod)
        saved = True
        msg = "❤️ Saqlanganlarga qo'shildi."
    b_row = db.query_one("SELECT ball FROM baho WHERE user_id=? AND kod=?", uid, kod)
    bn = await get_bot_username(c.bot)
    markup = kino_card_kb(
        kod=kod,
        nom=k["nom"] or kod,
        bot_username=bn,
        saved=saved,
        user_ball=int(b_row["ball"]) if b_row else 0,
        has_genre=bool(k["janr"]),
        sharer_id=uid,
    )
    with suppress(Exception):
        await c.message.edit_reply_markup(reply_markup=markup)
    await c.answer(msg)


# ---------- ADMIN: KINO QO'SHISH ----------
async def sorash(c: CallbackQuery, state: FSMContext, holat: State, matn: str, markup=BEKOR):
    await state.set_state(holat)
    await c.message.answer(matn, reply_markup=markup)
    await c.answer()


async def video_manba(m: Message, bot: Bot):
    """To'liq kino uchun (file_id, file_type, baza_chat, baza_msg)."""
    if m.video:
        fid, ftype = m.video.file_id, "video"
    elif m.document:
        fid, ftype = m.document.file_id, "document"
    else:
        return None, "video", None, None

    fo = getattr(m, "forward_origin", None)
    fchat = getattr(fo, "chat", None) if fo is not None else None
    if fchat is not None and db.query_one("SELECT 1 FROM baza WHERE chat_id=?", fchat.id):
        return fid, ftype, fchat.id, getattr(fo, "message_id", None)

    b = db.query_one("SELECT chat_id FROM baza LIMIT 1")
    if b:
        try:
            c = await bot.copy_message(b["chat_id"], m.chat.id, m.message_id)
            return fid, ftype, b["chat_id"], c.message_id
        except Exception as e:
            print("Baza kanalga nusxalab bo'lmadi:", e)
    return fid, ftype, None, None


async def e_lon(bot: Bot, kod: str, nom: str, info: str, qisqa: str | None, janr: str | None = None) -> str:
    k = db.query_one("SELECT nom FROM kanal WHERE post=1 LIMIT 1")
    if not k:
        return "ℹ️ E'lon kanali tanlanmagan."
    if not qisqa:
        return "ℹ️ Qisqa treyler video yo'q."
    try:
        bn = await get_bot_username(bot)
        matn = (
            "☝🏻 Aynan shu kinoni to’liq holatda botimizga joyladik 🎬\n\n"
            f"🍿 Kino kodi: {kod}\n\n"
            "To’liq kinoni bot orqali ko’rishingiz mumkin!\n\n"
            "Bizning botimiz:\n"
            f"📺 @{bn} 📺 ✔️"
        )
        await bot.send_video(
            kanal_id(k["nom"]),
            qisqa,
            caption=matn[:1000],
            reply_markup=kb([[btn("🎬 Kinoni olish", url=f"https://t.me/{bn}?start={kod}")]]),
        )
        return f"📣 {k['nom']} kanaliga e'lon qilindi."
    except Exception as e:
        print("E'lon joylanmadi:", e)
        return "⚠️ Kanalga e'lon joylab bo'lmadi (bot kanalda admin/post huquqiga egami?)."


@dp.callback_query(F.data == "add", is_admin)
async def add(c: CallbackQuery, state: FSMContext):
    await sorash(
        c,
        state,
        S.video,
        "1/6. QISQA treyler videoni yuboring (e'lon kanali uchun).\n"
        "Treyler bo'lmasa — «⏭ O'tkazib yuborish» ni bosing.",
        markup=SKIP_BEKOR,
    )


@dp.message(S.video, F.video, is_admin)
async def add_video(m: Message, state: FSMContext):
    await state.update_data(qisqa=m.video.file_id)
    await state.set_state(S.toliq)
    await m.answer(
        "2/6. Endi TO'LIQ kinoni yuboring (video yoki fayl ko'rinishida).\n"
        "Baza kanaldan forward qilsangiz, qayta yuklanmaydi.",
        reply_markup=BEKOR,
    )


@dp.message(S.video, F.text == "⏭ O'tkazib yuborish", is_admin)
async def add_video_skip(m: Message, state: FSMContext):
    await state.update_data(qisqa=None)
    await state.set_state(S.toliq)
    await m.answer(
        "2/6. Endi TO'LIQ kinoni yuboring (video yoki fayl ko'rinishida).",
        reply_markup=BEKOR,
    )


@dp.message(S.toliq, F.video | F.document, is_admin)
async def add_toliq(m: Message, state: FSMContext, bot: Bot):
    fid, ftype, sc, sm = await video_manba(m, bot)
    await state.update_data(file_id=fid, file_type=ftype, src_chat=sc, src_msg=sm)
    await state.set_state(S.kod)
    n = db.query_one("SELECT COALESCE(MAX(CAST(kod AS INTEGER)), 0) + 1 AS n FROM kino")["n"]
    note = "✅ Baza kanalga bog'landi.\n" if sc else "ℹ️ Baza kanal ulanmagan, file_id saqlanadi.\n"
    await m.answer(
        note + "3/6. Kodni tanlang yoki o'zingiz yozing:",
        reply_markup=reply([str(n)], ["❌ Bekor qilish"]),
    )


@dp.message(S.video, is_admin)
async def add_video_noto(m: Message):
    await m.answer("Iltimos, VIDEO yuboring yoki «⏭ O'tkazib yuborish» ni bosing.", reply_markup=SKIP_BEKOR)


@dp.message(S.toliq, is_admin)
async def add_toliq_noto(m: Message):
    await m.answer("Iltimos, VIDEO yoki FAYL yuboring.", reply_markup=BEKOR)


@dp.message(S.kod, F.text, is_admin)
async def add_kod(m: Message, state: FSMContext):
    kod = m.text.strip()
    if not (kod.isascii() and kod.isalnum() and len(kod) <= 20):
        await m.answer("Kod faqat lotin harflari va raqamlardan iborat bo'lsin (20 tagacha).")
    elif db.query_one("SELECT 1 FROM kino WHERE kod=?", kod):
        await m.answer("Bu kod band. Boshqasini yozing.")
    else:
        await state.update_data(kod=kod)
        await state.set_state(S.nom)
        await m.answer("4/6. Kino nomini yozing.", reply_markup=BEKOR)


@dp.message(S.nom, F.text, is_admin)
async def add_nom(m: Message, state: FSMContext):
    await state.update_data(nom=m.text.strip())
    await state.set_state(S.janr)
    await m.answer("5/6. Janrni tanlang yoki yozing.", reply_markup=janr_reply())


@dp.message(S.janr, F.text, is_admin)
async def add_janr(m: Message, state: FSMContext):
    await state.update_data(janr=m.text.replace(":", "").strip()[:20])
    await state.set_state(S.info)
    await m.answer(
        "6/6. Ma'lumot yozing (chiqqan yili, davlati, tili, mazmuni).",
        reply_markup=BEKOR,
    )


@dp.message(S.info, F.text, is_admin)
async def add_info_preview(m: Message, state: FSMContext):
    await state.update_data(info=m.text.strip())
    d = await state.get_data()
    await state.set_state(S.preview)
    has_qisqa = "Ha ✅" if d.get("qisqa") else "Yo'q"
    baza_txt = "Ulangan ✅" if d.get("src_chat") else "Faqat file_id"
    summary = (
        "👀 Saqlashdan oldin tekshiring:\n\n"
        f"🔢 Kod: {d['kod']}\n"
        f"🎬 Nomi: {d['nom']}\n"
        f"🎭 Janr: {d['janr']}\n"
        f"🎞 Turi: {d.get('file_type', 'video')} | Baza: {baza_txt}\n"
        f"🎬 Treyler: {has_qisqa}\n\n"
        f"📝 Ma'lumot:\n{d['info']}"
    )
    rows = []
    if d.get("qisqa"):
        rows.append([btn("✅ Saqlash va e'lon qilish", "add_ok:post")])
    rows.append([btn("💾 Faqat saqlash (e'lonsiz)", "add_ok:only")])
    rows.append([btn("❌ Bekor qilish", "add_cancel")])
    await m.answer(summary[:4000], reply_markup=kb(rows))


@dp.callback_query(S.preview, F.data.startswith("add_ok:"), is_admin)
async def add_commit(c: CallbackQuery, state: FSMContext):
    mode = c.data.split(":", 1)[1]
    d = await state.get_data()
    await state.clear()
    db.execute(
        """INSERT INTO kino (kod, file_id, nom, info, qisqa, janr, src_chat, src_msg, file_type, sana)
           VALUES (?,?,?,?,?,?,?,?,?, CURRENT_DATE)
           ON CONFLICT(kod) DO UPDATE SET
               file_id=excluded.file_id, nom=excluded.nom, info=excluded.info,
               qisqa=excluded.qisqa, janr=excluded.janr, src_chat=excluded.src_chat,
               src_msg=excluded.src_msg, file_type=excluded.file_type""",
        d["kod"], d["file_id"], d["nom"], d["info"], d.get("qisqa"), d.get("janr"),
        d.get("src_chat"), d.get("src_msg"), d.get("file_type", "video"),
    )
    if d.get("src_chat") and d.get("src_msg"):
        with suppress(Exception):
            await c.bot.edit_message_caption(
                chat_id=d["src_chat"],
                message_id=d["src_msg"],
                caption=f"{d['kod']} | {d['nom']} | {d['info']}"[:1000],
            )
    e_msg = ""
    if mode == "post":
        e_msg = "\n" + await e_lon(c.bot, d["kod"], d["nom"], d["info"], d.get("qisqa"), d.get("janr"))
    bn = await get_bot_username(c.bot)
    await safe_edit_text(
        c.message,
        f"✅ Kino saqlandi!\n🔢 Kod: {d['kod']}\n🔗 https://t.me/{bn}?start={d['kod']}{e_msg}",
        reply_markup=admin_movie_kb(d["kod"], bool(d.get("qisqa"))),
    )
    await c.answer("Saqlandi!")


@dp.callback_query(S.preview, F.data == "add_cancel", is_admin)
async def add_cancel(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit_text(c.message, "❌ Kino qo'shish bekor qilindi.", reply_markup=admin_back_kb())
    await c.answer()


# ---------- ADMIN: QIDIRISH VA TAHRIRLASH ----------
@dp.callback_query(F.data == "afind", is_admin)
async def afind_start(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.afind, "Tahrirlash uchun kino kodini yoki nomini yozing:")


@dp.message(S.afind, F.text, is_admin)
async def afind_run(m: Message, state: FSMContext):
    await state.clear()
    q = m.text.strip()
    exact = db.query_one("SELECT kod, nom, korish FROM kino WHERE kod=?", q)
    if exact:
        await m.answer(
            f"🔎 Topildi: {exact['kod']} — {exact['nom']}",
            reply_markup=kb([[btn("✏️ Tahrirlash", f"kino:{exact['kod']}")], [btn("🛠 Panel", "ap:home")]]),
        )
        return
    rows = db.qidir(q, limit=12)
    if not rows:
        await m.answer("Hech narsa topilmadi.", reply_markup=admin_back_kb())
        return
    buttons = [[btn(movie_item_label(r), f"kino:{r['kod']}")] for r in rows]
    buttons.append([btn("🛠 Panel", "ap:home")])
    await m.answer(f"🔎 «{q}» bo'yicha topildi:", reply_markup=kb(buttons))


@dp.callback_query(F.data.startswith("list:"), is_admin)
async def kinolar(c: CallbackQuery):
    bet = int(c.data[5:])
    q = db.query_all(
        """SELECT k.kod, k.nom, k.korish, COALESCE(AVG(b.ball), 0) AS avg_ball
           FROM kino k LEFT JOIN baho b ON b.kod = k.kod
           GROUP BY k.kod ORDER BY k.rowid DESC LIMIT ? OFFSET ?""",
        PAGE_SIZE + 1, bet * PAGE_SIZE,
    )
    rows = [[btn(movie_item_label(x), f"kino:{x['kod']}")] for x in q[:PAGE_SIZE]]
    nav = pagination_row("list", bet, len(q) > PAGE_SIZE)
    if nav:
        rows.append(nav)
    rows.append([btn("🔎 Qidirish", "afind"), btn("🛠 Panel", "ap:home")])
    await safe_edit_text(
        c.message,
        f"🎬 Kinolar ro'yxati (sahifa {bet + 1}):" if q else "Kino yo'q.",
        reply_markup=kb(rows),
    )
    await c.answer()


@dp.callback_query(F.data.startswith("kino:"), is_admin)
async def bitta(c: CallbackQuery):
    kod = c.data[5:]
    k = db.query_one("SELECT * FROM kino WHERE kod=?", kod)
    if not k:
        await c.answer("Kino topilmadi.", show_alert=True)
        return
    avg, n = db.kino_reyting(kod)
    baza_ok = "Ha ✅" if (k["src_chat"] and k["src_msg"]) else "Yo'q"
    qisqa_ok = "Ha ✅" if k["qisqa"] else "Yo'q"
    text = (
        f"🎬 {k['nom']}\n"
        f"🔢 Kod: {kod} | 🎭 Janr: {k['janr'] or '-'}\n"
        f"👁 Ko'rishlar: {k['korish']} | ⭐ {avg:.1f} ({n} ta)\n"
        f"🗄 Baza: {baza_ok} | 🎬 Treyler: {qisqa_ok}\n\n"
        f"{k['info'] or ''}"
    )[:4000]
    await safe_edit_text(c.message, text, reply_markup=admin_movie_kb(kod, bool(k["qisqa"])))
    await c.answer()


@dp.callback_query(F.data.startswith("repost:"), is_admin)
async def repost_kino(c: CallbackQuery):
    kod = c.data[7:]
    k = db.query_one("SELECT * FROM kino WHERE kod=?", kod)
    if not k:
        await c.answer("Kino topilmadi.", show_alert=True)
        return
    res = await e_lon(c.bot, kod, k["nom"], k["info"] or "", k["qisqa"], k["janr"])
    await c.answer(res[:190], show_alert=True)


@dp.callback_query(F.data.startswith("edit:"), is_admin)
async def tahrir(c: CallbackQuery, state: FSMContext):
    _, maydon, kod = c.data.split(":", 2)
    await state.update_data(maydon=maydon, kod=kod)
    prompts = {
        "file_id": ("Yangi TO'LIQ videoni yoki faylni yuboring:", BEKOR),
        "qisqa": ("Yangi QISQA treyler videoni yuboring:", BEKOR),
        "janr": ("Yangi janrni tanlang yoki yozing:", janr_reply()),
        "kod": ("Yangi kodni yozing (lotin harf/raqam, 20 tagacha):", BEKOR),
        "nom": ("Yangi nomini yozing:", BEKOR),
        "info": ("Yangi ma'lumotni yozing:", BEKOR),
    }
    text, markup = prompts[maydon]
    await sorash(c, state, S.edit, text, markup=markup)


@dp.message(S.edit, is_admin)
async def tahrir_saqla(m: Message, state: FSMContext, bot: Bot):
    d = await state.get_data()
    maydon, kod = d["maydon"], d["kod"]

    if maydon == "file_id":
        if not (m.video or m.document):
            await m.answer("Video yoki fayl yuboring.")
            return
        fid, ftype, sc, sm = await video_manba(m, bot)
        db.execute(
            "UPDATE kino SET file_id=?, file_type=?, src_chat=?, src_msg=? WHERE kod=?",
            fid, ftype, sc, sm, kod,
        )
    elif maydon == "qisqa":
        if not m.video:
            await m.answer("Treyler sifatida VIDEO yuboring.")
            return
        db.execute("UPDATE kino SET qisqa=? WHERE kod=?", m.video.file_id, kod)
    elif maydon == "kod":
        new_kod = (m.text or "").strip()
        if not (new_kod.isascii() and new_kod.isalnum() and len(new_kod) <= 20):
            await m.answer("Kod faqat lotin harflari va raqamlardan iborat bo'lsin (20 tagacha).")
            return
        if new_kod != kod and db.query_one("SELECT 1 FROM kino WHERE kod=?", new_kod):
            await m.answer("Bu kod band. Boshqasini yozing.")
            return
        if new_kod != kod:
            db.rename_kino_code(kod, new_kod)
            kod = new_kod
    else:
        if not m.text:
            await m.answer("Matn yuboring.")
            return
        qiymat = m.text.strip()
        if maydon == "janr":
            qiymat = qiymat.replace(":", "")[:20]
        if maydon in ("nom", "info", "janr"):
            db.execute(f"UPDATE kino SET {maydon}=? WHERE kod=?", qiymat, kod)

    await state.clear()
    k = db.query_one("SELECT qisqa FROM kino WHERE kod=?", kod)
    await m.answer(
        f"✅ Yangilandi (Kod: {kod}).",
        reply_markup=admin_movie_kb(kod, bool(k and k["qisqa"])),
    )


@dp.callback_query(F.data.startswith("del:"), is_admin)
async def ochir_sorov(c: CallbackQuery):
    kod = c.data[4:]
    await safe_edit_text(
        c.message,
        f"❓ `{kod}` kodli kinoni rostdan ham o'chirmoqchimisiz?\n(Baholar va saqlanganlardan ham o'chadi.)",
        reply_markup=kb([
            [btn("🗑 Ha, o'chirish", f"yes:{kod}"), btn("❌ Bekor qilish", f"kino:{kod}")],
        ]),
    )
    await c.answer()


@dp.callback_query(F.data.startswith("yes:"), is_admin)
async def ochir(c: CallbackQuery):
    kod = c.data[4:]
    db.delete_kino(kod)
    await safe_edit_text(c.message, f"🗑 `{kod}` o'chirildi.", reply_markup=kb([[btn("🔙 Ro'yxatga", "list:0")]]))
    await c.answer()


# ---------- ADMIN: KANALLAR ----------
@dp.callback_query(F.data == "kadd", is_admin)
async def kadd(c: CallbackQuery, state: FSMContext):
    await sorash(
        c,
        state,
        S.kanal,
        "Avval botni kanalga admin qiling (maxfiy kanalda «Foydalanuvchilarni taklif qilish» huquqi bilan).\n\n"
        "• Ochiq kanal: @username yuboring.\n"
        "• Maxfiy kanal: shu kanaldan ISTALGAN xabarni (matn/rasm/video) forward qiling yoki -100... ID yuboring.",
    )


@dp.message(S.kanal, is_admin)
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
    else:
        nom = str(chat.id)
        havola = getattr(chat, "invite_link", None)
        if not havola:
            try:
                havola = (await bot.create_chat_invite_link(chat.id, name="Kino bot")).invite_link
            except Exception:
                await m.answer(
                    "Taklif havolasini yaratib bo'lmadi. Botga «Foydalanuvchilarni taklif qilish» huquqini bering."
                )
                return
    # Agar shu chat_id eski username/nom bilan turgan bo'lsa, eski yozuvni yangilash/tozalash
    old_row = db.query_one("SELECT nom FROM kanal WHERE chat_id=? AND nom!=?", chat.id, nom)
    if old_row:
        db.delete_kanal_zayavka(old_row["nom"], chat.id)
    db.execute("INSERT OR IGNORE INTO kanal (nom, tur, chat_id) VALUES (?, 'kanal', ?)", nom, chat.id)
    db.execute(
        "UPDATE kanal SET havola=?, sarlavha=?, tur='kanal', chat_id=? WHERE nom=?",
        havola, chat.title, chat.id, nom,
    )
    clear_sub_cache()
    await state.clear()
    await m.answer(f"✅ Kanal qo'shildi: {chat.title}", reply_markup=admin_back_kb())


async def render_klist(c: CallbackQuery):
    q = db.query_all("SELECT * FROM kanal")
    rows = []
    for x in q:
        qator = [btn(f"🗑 {kanal_nomi(x)}"[:34], f"kdel:{x['nom']}")]
        if x["tur"] != "havola":
            qator.append(btn("✅ E'lon kanali" if x["post"] else "📣 E'lon qilish", f"kpost:{x['nom']}"))
        rows.append(qator)
    rows.append([btn("➕ Kanal", "kadd"), btn("🔗 Havola", "hadd"), btn("🛠 Panel", "ap:home")])
    text = "🗑 tugmasi o'chiradi.\n📣 tugmasi treylerlar e'lon qilinadigan kanalni tanlaydi." if q else "Kanal/havola yo'q."
    await safe_edit_text(c.message, text, reply_markup=kb(rows))


@dp.callback_query(F.data == "klist", is_admin)
async def klist(c: CallbackQuery):
    await render_klist(c)
    await c.answer()


@dp.callback_query(F.data.startswith("kpost:"), is_admin)
async def kpost(c: CallbackQuery):
    nom = c.data[6:]
    db.execute_many_tx([
        ("UPDATE kanal SET post=0", ()),
        ("UPDATE kanal SET post=1 WHERE nom=?", (nom,)),
    ])
    await c.answer(f"E'lon kanali: {nom}")
    await render_klist(c)


@dp.callback_query(F.data.startswith("kdel:"), is_admin)
async def kdel(c: CallbackQuery):
    nom = c.data[5:]
    krow = db.query_one("SELECT chat_id FROM kanal WHERE nom=?", nom)
    cid = krow["chat_id"] if krow and "chat_id" in krow.keys() else None
    db.delete_kanal_zayavka(nom, cid)
    clear_sub_cache()
    await c.answer("Olib tashlandi.")
    await render_klist(c)


# ---------- ADMIN: MAJBURIY HAVOLA ----------
@dp.callback_query(F.data == "hadd", is_admin)
async def hadd(c: CallbackQuery, state: FSMContext):
    await sorash(
        c,
        state,
        S.hnom,
        "Tugma nomini yozing, masalan: 📸 Instagram\n\n"
        "ℹ️ Telegram botlar Instagram obunasini tekshira olmaydi; foydalanuvchi tugmani bosgach davom etadi.",
    )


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
    db.execute(
        "INSERT INTO kanal (nom, post, havola, sarlavha, tur) VALUES (?, 0, ?, ?, 'havola')",
        f"link:{int(time.time())}", url, d["hnom"],
    )
    clear_sub_cache()
    await state.clear()
    await m.answer(f"✅ Havola qo'shildi: {d['hnom']}", reply_markup=admin_back_kb())


# ---------- ADMIN: ADMINLAR ----------
@dp.callback_query(F.data.in_({"aadd", "alist", "tiklash_btn"}), F.from_user.id != OWNER)
async def ruxsat_yoq(c: CallbackQuery):
    await c.answer("Faqat bosh admin uchun.", show_alert=True)


@dp.callback_query(F.data == "aadd", is_admin)
async def aadd(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.admin, "Yangi adminning ID raqamini yuboring (👤 Hisobim bo'limida ko'rinadi).")


@dp.message(S.admin, F.text, is_admin)
async def admin_saqla(m: Message, state: FSMContext):
    t = m.text.strip()
    if not t.isdigit():
        await m.answer("Faqat musbat raqam yuboring.")
        return
    uid = int(t)
    u = db.query_one("SELECT ism, username FROM users WHERE id=?", uid)
    db.execute(
        "INSERT OR REPLACE INTO admins (id, ism, username) VALUES (?, ?, ?)",
        uid, u["ism"] if u else None, u["username"] if u else None,
    )
    await state.clear()
    await m.answer(f"✅ Admin qo'shildi: {uid}", reply_markup=admin_back_kb())


@dp.callback_query(F.data == "alist", is_admin)
async def alist(c: CallbackQuery):
    q = db.query_all(
        """SELECT a.id, COALESCE(a.ism, u.ism) AS ism, COALESCE(a.username, u.username) AS username
           FROM admins a LEFT JOIN users u ON u.id = a.id"""
    )
    rows = []
    for x in q:
        label = x["ism"] or str(x["id"])
        if x["username"]:
            label += f" (@{x['username']})"
        rows.append([btn(f"🗑 {label}"[:42], f"adel:{x['id']}")])
    rows.append([btn("👑 Admin qo'shish", "aadd"), btn("🛠 Panel", "ap:home")])
    await safe_edit_text(
        c.message,
        "O'chirish uchun adminni bosing:" if q else "Qo'shimcha admin yo'q.",
        reply_markup=kb(rows),
    )
    await c.answer()


@dp.callback_query(F.data.startswith("adel:"), F.from_user.id == OWNER)
async def adel(c: CallbackQuery):
    db.execute("DELETE FROM admins WHERE id=?", int(c.data[5:]))
    await c.answer("Admin olib tashlandi.")
    await alist(c)


# ---------- ADMIN: BAZA KANAL ----------
@dp.channel_post(F.video | F.document)
async def baza_post(m: Message, bot: Bot):
    if not db.query_one("SELECT 1 FROM baza WHERE chat_id=?", m.chat.id):
        return
    q = [x.strip() for x in (m.caption or "").split("|", 2)]
    if len(q) < 2 or not q[1] or not (q[0].isascii() and q[0].isalnum() and len(q[0]) <= 20):
        await bot.send_message(
            OWNER,
            "⚠️ Baza kanalga video joylandi, lekin izoh noto'g'ri.\n"
            "To'g'ri shakli: `101 | Kino nomi | Ma'lumot`",
            parse_mode="Markdown",
        )
        return
    info = q[2] if len(q) > 2 else ""
    if m.video:
        fid, ftype = m.video.file_id, "video"
    else:
        fid, ftype = m.document.file_id, "document"
    db.execute(
        """INSERT INTO kino (kod, file_id, file_type, nom, info, src_chat, src_msg, sana)
           VALUES (?,?,?,?,?,?,?, CURRENT_DATE)
           ON CONFLICT(kod) DO UPDATE SET
               file_id=excluded.file_id, file_type=excluded.file_type,
               nom=excluded.nom, info=excluded.info,
               src_chat=excluded.src_chat, src_msg=excluded.src_msg""",
        q[0], fid, ftype, q[1], info, m.chat.id, m.message_id,
    )
    await bot.send_message(OWNER, f"✅ Bazadan saqlandi: {q[0]} — {q[1]}")


@dp.callback_query(F.data == "badd", is_admin)
async def badd(c: CallbackQuery, state: FSMContext):
    await sorash(
        c,
        state,
        S.baza,
        "1) Kino saqlanadigan kanal oching, botni unga admin qiling.\n"
        "2) Shu kanaldan istalgan xabarni menga forward qiling (yoki @username / -100... ID yuboring).",
    )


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
    db.execute("INSERT OR REPLACE INTO baza (chat_id, nom) VALUES (?, ?)", chat_id, nom)
    await state.clear()
    await m.answer(
        f"✅ Baza kanal qo'shildi: {nom}\n\n"
        "Izoh shakli: `101 | Kino nomi | Ma'lumot`",
        parse_mode="Markdown",
        reply_markup=admin_back_kb(),
    )


@dp.callback_query(F.data == "blist", is_admin)
async def blist(c: CallbackQuery):
    q = db.query_all("SELECT chat_id, nom FROM baza")
    rows = [[btn(f"🗑 {x['nom']}", f"bdel:{x['chat_id']}")] for x in q]
    rows.append([btn("➕ Baza kanal ulash", "badd"), btn("🛠 Panel", "ap:home")])
    await safe_edit_text(
        c.message,
        "O'chirish uchun baza kanalni bosing:" if q else "Baza kanal ulanmagan.",
        reply_markup=kb(rows),
    )
    await c.answer()


@dp.callback_query(F.data.startswith("bdel:"), is_admin)
async def bdel(c: CallbackQuery):
    db.execute("DELETE FROM baza WHERE chat_id=?", int(c.data[5:]))
    await c.answer("Baza kanal olib tashlandi (kinolar saqlanib qoladi).")
    await blist(c)


# ---------- ADMIN: ZAXIRA VA TIKLASH ----------
async def send_backup_to(bot: Bot, chat_id: int, caption: str):
    path = f"zaxira_{int(time.time())}.db"
    try:
        db.backup_db(path)
        await bot.send_document(chat_id, FSInputFile(path, filename="kino.db"), caption=caption)
    finally:
        with suppress(OSError):
            os.remove(path)


@dp.message(Command("zaxira"), is_admin)
async def zaxira_cmd(m: Message):
    await send_backup_to(m.bot, m.chat.id, "🗄 Baza zaxirasi. Qaytarish: /tiklash")


@dp.callback_query(F.data == "zaxira_btn", is_admin)
async def zaxira_btn(c: CallbackQuery):
    await c.answer("Zaxira tayyorlanmoqda...")
    await send_backup_to(c.bot, c.from_user.id, "🗄 Baza zaxirasi. Qaytarish: /tiklash")


@dp.callback_query(F.data == "tiklash_btn", F.from_user.id == OWNER)
async def tiklash_btn(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.tiklash, "Zaxira faylini (kino.db) yuboring. Joriy baza tekshirilib, xavfsiz yangilanadi.")


@dp.message(Command("tiklash"), F.from_user.id == OWNER)
async def tiklash_sorov(m: Message, state: FSMContext):
    await state.set_state(S.tiklash)
    await m.answer("Zaxira faylini (kino.db) yuboring. Joriy baza tekshirilib, xavfsiz yangilanadi.", reply_markup=BEKOR)


@dp.message(S.tiklash, F.document, F.from_user.id == OWNER)
async def tiklash(m: Message, state: FSMContext, bot: Bot):
    tmp = f"tiklash_{int(time.time())}.db"
    try:
        await bot.download(m.document, destination=tmp)
        n = db.restore_db(tmp)
    except Exception as e:
        await m.answer(f"⚠️ Fayl yaroqsiz yoki tiklab bo'lmadi: {e}", reply_markup=admin_back_kb())
        return
    finally:
        with suppress(OSError):
            os.remove(tmp)
    clear_sub_cache()
    await state.clear()
    await m.answer(f"✅ Baza tiklandi va yangi strukturaga moslandi. Kinolar: {n}", reply_markup=admin_back_kb())


async def avto_zaxira(bot: Bot):
    while True:
        await asyncio.sleep(24 * 3600)
        try:
            await send_backup_to(bot, OWNER, "🗄 Kunlik avtomatik zaxira. Qaytarish: /tiklash")
        except Exception as e:
            print("Zaxira yuborilmadi:", e)


# ---------- ADMIN: BLOKLASH ----------
@dp.callback_query(F.data == "ban_menu", is_admin)
async def ban_menu(c: CallbackQuery, state: FSMContext):
    await sorash(
        c,
        state,
        S.ban_input,
        "Foydalanuvchi ID raqamini yuboring:\n"
        "• Agar bloklanmagan bo'lsa — bloklanadi.\n"
        "• Agar bloklangan bo'lsa — blokdan chiqariladi.",
    )


@dp.message(S.ban_input, F.text, is_admin)
async def ban_toggle(m: Message, state: FSMContext):
    t = m.text.strip()
    if not t.isdigit() or int(t) == OWNER:
        await m.answer("Noto'g'ri ID (bosh adminni bloklab bo'lmaydi).", reply_markup=admin_back_kb())
        return
    uid = int(t)
    await state.clear()
    if db.is_banned(uid):
        db.execute("DELETE FROM banned WHERE id=?", uid)
        await m.answer(f"✅ `{uid}` blokdan chiqarildi.", parse_mode="Markdown", reply_markup=admin_back_kb())
    else:
        db.execute("INSERT OR IGNORE INTO banned (id) VALUES (?)", uid)
        await m.answer(f"🚫 `{uid}` bloklandi.", parse_mode="Markdown", reply_markup=admin_back_kb())


@dp.message(Command("ban", "unban"), is_admin)
async def ban_cmd(m: Message, command: CommandObject):
    a = (command.args or "").strip()
    if not a.isdigit() or int(a) == OWNER:
        await m.answer(f"Shakli: /{command.command} 123456789")
        return
    if command.command == "ban":
        db.execute("INSERT OR IGNORE INTO banned (id) VALUES (?)", int(a))
        await m.answer("🚫 Bloklandi.")
    else:
        db.execute("DELETE FROM banned WHERE id=?", int(a))
        await m.answer("✅ Blokdan chiqarildi.")


# ---------- ADMIN: STATISTIKA ----------
@dp.callback_query(F.data == "stat", is_admin)
async def statistika(c: CallbackQuery):
    s = db.query_one(
        """SELECT
            (SELECT COUNT(*) FROM users) AS u,
            (SELECT COUNT(*) FROM users WHERE sana = CURRENT_DATE) AS today,
            (SELECT COUNT(*) FROM users WHERE sana >= date('now', '-7 day')) AS week,
            (SELECT COUNT(*) FROM users WHERE COALESCE(is_active, 1)=1) AS active,
            (SELECT COUNT(*) FROM banned) AS banned,
            (SELECT COUNT(*) FROM kino) AS k,
            (SELECT COALESCE(SUM(korish), 0) FROM kino) AS views,
            (SELECT COUNT(*) FROM saqlangan) AS saves,
            (SELECT COUNT(*) FROM baho) AS ratings"""
    )
    top = db.query_all("SELECT kod, nom, korish FROM kino ORDER BY korish DESC LIMIT 5")
    refs = db.query_all(
        """SELECT u.ref_by AS id, COUNT(*) AS cnt, r.ism, r.username
           FROM users u LEFT JOIN users r ON r.id = u.ref_by
           WHERE u.ref_by IS NOT NULL GROUP BY u.ref_by ORDER BY cnt DESC LIMIT 5"""
    )
    top_matn = "\n".join(
        f"{i}. {t['nom']} ({t['kod']}): {t['korish']} ta" for i, t in enumerate(top, 1)
    ) or "hali yo'q"
    ref_matn = "\n".join(
        f"{i}. {r['ism'] or r['id']} ({r['cnt']} ta)" for i, r in enumerate(refs, 1)
    ) or "hali yo'q"

    text = (
        "📊 Batafsil statistika\n\n"
        f"👥 Jami foydalanuvchilar: {s['u']}\n"
        f"• Faol: {s['active']} | Bloklangan: {s['banned']}\n"
        f"• Bugun: +{s['today']} | 7 kunda: +{s['week']}\n\n"
        f"🎬 Kinolar: {s['k']}\n"
        f"👁 Jami ko'rishlar: {s['views']}\n"
        f"❤️ Saqlanganlar: {s['saves']} | ⭐ Baholar: {s['ratings']}\n\n"
        f"🔥 Top 5 kino:\n{top_matn}\n\n"
        f"🤝 Top taklif qilganlar:\n{ref_matn}"
    )
    await safe_edit_text(c.message, text, reply_markup=admin_back_kb())
    await c.answer()


# ---------- ADMIN: XABAR TARQATISH ----------
@dp.callback_query(F.data == "xabar", is_admin)
async def xabar_start(c: CallbackQuery, state: FSMContext):
    await sorash(c, state, S.xabar, "Hammaga yuboriladigan xabarni yuboring (matn, rasm, video...).")


@dp.message(S.xabar, is_admin)
async def xabar_preview(m: Message, state: FSMContext):
    cnt = db.query_one(
        "SELECT COUNT(*) AS n FROM users WHERE COALESCE(is_active, 1)=1 "
        "AND id NOT IN (SELECT id FROM banned)"
    )["n"]
    await state.update_data(bc_chat=m.chat.id, bc_msg=m.message_id)
    await state.set_state(S.xabar_confirm)
    await m.answer(
        f"📨 Xabar {cnt} ta faol foydalanuvchiga yuboriladi. Tasdiqlaysizmi?",
        reply_markup=kb([
            [btn("✅ Ha, yuborish", "bc:go"), btn("❌ Bekor qilish", "bc:cancel")],
        ]),
    )


@dp.callback_query(S.xabar_confirm, F.data == "bc:cancel", is_admin)
async def xabar_cancel(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit_text(c.message, "❌ Xabar tarqatish bekor qilindi.", reply_markup=admin_back_kb())
    await c.answer()


@dp.callback_query(S.xabar_confirm, F.data == "bc:go", is_admin)
async def tarqatish(c: CallbackQuery, state: FSMContext, bot: Bot):
    d = await state.get_data()
    await state.clear()
    users = db.query_all(
        "SELECT id FROM users WHERE COALESCE(is_active, 1)=1 "
        "AND id NOT IN (SELECT id FROM banned)"
    )
    total = len(users)
    t0 = time.monotonic()
    sent, blocked, failed = 0, 0, 0
    await safe_edit_text(c.message, f"⏳ Yuborilmoqda: 0 / {total}...")
    await c.answer()

    for idx, u in enumerate(users, 1):
        uid = u["id"]
        try:
            try:
                await bot.copy_message(uid, d["bc_chat"], d["bc_msg"])
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
                await bot.copy_message(uid, d["bc_chat"], d["bc_msg"])
            sent += 1
        except TelegramForbiddenError:
            blocked += 1
            db.execute("UPDATE users SET is_active=0 WHERE id=?", uid)
        except Exception:
            failed += 1
        if idx % 50 == 0:
            with suppress(Exception):
                await safe_edit_text(c.message, f"⏳ Yuborilmoqda: {idx} / {total} (yetdi: {sent})")
        await asyncio.sleep(0.05)

    elapsed = int(time.monotonic() - t0)
    await safe_edit_text(
        c.message,
        "✅ Xabar tarqatish yakunlandi!\n\n"
        f"• Yetkazildi: {sent}\n"
        f"• Botni bloklagan (nofaol qilindi): {blocked}\n"
        f"• Boshqa xatolar: {failed}\n"
        f"• Vaqt: {elapsed} soniya",
        reply_markup=admin_back_kb(),
    )


# ---------- INLINE QIDIRUV ----------
@dp.inline_query()
async def inline_qidiruv(q: InlineQuery, bot: Bot):
    t = q.query.strip()
    if t:
        topildi = db.qidir(t, 20)
    else:
        topildi = db.query_all(
            """SELECT k.kod, k.nom, k.janr, k.korish,
                      COALESCE(AVG(b.ball), 0) AS avg_ball,
                      COUNT(b.ball) AS baho_soni
               FROM kino k LEFT JOIN baho b ON b.kod = k.kod
               GROUP BY k.kod ORDER BY k.korish DESC LIMIT 20"""
        )
    bn = await get_bot_username(bot)
    natija = []
    for r in topildi:
        havola = f"https://t.me/{bn}?start={r['kod']}_r{q.from_user.id}"
        parts = [f"Kod: {r['kod']}"]
        if r["janr"]:
            parts.append(r["janr"])
        if r["avg_ball"]:
            parts.append(f"⭐ {r['avg_ball']:.1f}")
        if r["korish"]:
            parts.append(f"👁 {r['korish']}")
        natija.append(
            InlineQueryResultArticle(
                id=r["kod"],
                title=r["nom"],
                description=" • ".join(parts),
                input_message_content=InputTextMessageContent(
                    message_text=f"🎬 {html.escape(r['nom'] or '')}\n🔢 Kod: {r['kod']}\n\n👉 {havola}",
                    parse_mode="HTML",
                ),
                reply_markup=kb([[btn("🎬 Kinoni ko'rish", url=havola)]]),
            )
        )
    await q.answer(natija, cache_time=30, is_personal=False)


# ---------- KOD YOKI NOM ----------
@dp.message(F.text)
async def matn_qidir(m: Message):
    t = m.text.strip()
    if db.query_one("SELECT 1 FROM kino WHERE kod=?", t):
        await yubor(m, t, uid=m.from_user.id)
        return
    topildi = [] if t.isdigit() else db.qidir(t, limit=12)
    if topildi:
        rows = [[btn(movie_item_label(r), f"see:{r['kod']}")] for r in topildi]
        await m.answer(f"🔎 «{t}» bo'yicha topildi ({len(topildi)} ta):", reply_markup=kb(rows))
    else:
        await yubor(m, t, uid=m.from_user.id)


async def main():
    if not TOKEN or not OWNER:
        raise SystemExit("BOT_TOKEN va ADMIN_ID ni o'rnating")
    bot = Bot(TOKEN)
    await get_bot_username(bot)
    zaxira_vazifa = asyncio.create_task(avto_zaxira(bot))
    try:
        n = db.query_one("SELECT COUNT(*) n FROM kino")["n"]
        with suppress(Exception):
            await bot.send_message(
                OWNER,
                f"✅ Bot ishga tushdi. Kinolar: {n}"
                + ("\n⚠️ Baza bo'sh. Zaxira faylingiz bo'lsa /tiklash ni bosing." if n == 0 else ""),
            )
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        zaxira_vazifa.cancel()
        with suppress(asyncio.CancelledError):
            await zaxira_vazifa
        db.close_db()


if __name__ == "__main__":
    asyncio.run(main())
