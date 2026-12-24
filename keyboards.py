from urllib.parse import quote

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

JANRLAR = [
    "Jangari", "Komediya", "Drama", "Qo'rqinchli", "Fantastika", "Multfilm",
    "Melodrama", "Sarguzasht", "Triller", "Tarixiy", "Boshqa",
]


def btn(text: str, data: str | None = None, url: str | None = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data, url=url)


def kb(rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def reply(*rows) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        resize_keyboard=True,
        keyboard=[[KeyboardButton(text=t) for t in r] for r in rows],
    )


MENU = reply(
    ["🔍 Qidirish", "🎭 Janrlar"],
    ["🎲 Tasodifiy", "🔥 Top"],
    ["🆕 Yangi", "⭐ Reyting"],
    ["❤️ Saqlanganlar", "👤 Hisobim"],
    ["✍️ Adminga yozish", "ℹ️ Yordam"],
)

BEKOR = reply(["❌ Bekor qilish"])
SKIP_BEKOR = reply(["⏭ O'tkazib yuborish"], ["❌ Bekor qilish"])

ADMIN_PANEL = kb([
    [btn("🎬 Kino qo'shish", "add"), btn("✏️ Kinolar / Tahrir", "list:0")],
    [btn("🔎 Admin qidiruv", "afind"), btn("📊 Statistika", "stat")],
    [btn("📢 Majburiy kanal +", "kadd"), btn("📝 Kanallar ro'yxati", "klist")],
    [btn("🔗 Havola + (Instagram)", "hadd"), btn("🗄 Baza kanallar", "blist")],
    [btn("➕ Baza kanal ulash", "badd"), btn("📨 Xabar yuborish", "xabar")],
    [btn("💾 Zaxira olish", "zaxira_btn"), btn("♻️ Bazani tiklash", "tiklash_btn")],
    [btn("🚫 Ban / Unban", "ban_menu"), btn("👥 Adminlar", "alist")],
    [btn("👑 Admin qo'shish", "aadd"), btn("🏠 Foydalanuvchi menyusi", "to_user_menu")],
])


def admin_back_kb() -> InlineKeyboardMarkup:
    return kb([[btn("🔙 Admin panel", "ap:home")]])


def janr_reply() -> ReplyKeyboardMarkup:
    qatorlar = [JANRLAR[i:i + 3] for i in range(0, len(JANRLAR), 3)]
    return reply(*qatorlar, ["❌ Bekor qilish"])


def kino_card_kb(kod: str, nom: str, bot_username: str, saved: bool,
                 user_ball: int = 0, has_genre: bool = False,
                 sharer_id: int | None = None) -> InlineKeyboardMarkup:
    start_arg = f"{kod}_r{sharer_id}" if sharer_id else kod
    havola = f"https://t.me/{bot_username}?start={start_arg}"
    ulash = f"https://t.me/share/url?url={quote(havola)}&text={quote('🎬 ' + nom)}"
    rating_row = [
        btn(f"{i}⭐{'•' if i == user_ball else ''}", f"baho:{i}:{kod}")
        for i in range(1, 6)
    ]
    save_text = "✅ Saqlangan" if saved else "❤️ Saqlash"
    rows = [
        rating_row,
        [btn(save_text, f"save:{kod}"), btn("📤 Ulashish", url=ulash)],
    ]
    bottom = []
    if has_genre:
        bottom.append(btn("🎭 O'xshash kinolar", f"sim:{kod}"))
    bottom.append(btn("🏠 Menyu", "home"))
    rows.append(bottom)
    return kb(rows)


def admin_movie_kb(kod: str, has_qisqa: bool) -> InlineKeyboardMarkup:
    rows = [
        [btn("✏️ Nomi", f"edit:nom:{kod}"), btn("✏️ Ma'lumot", f"edit:info:{kod}")],
        [btn("🔢 Kodni o'zgartirish", f"edit:kod:{kod}"), btn("🎭 Janr", f"edit:janr:{kod}")],
        [btn("🎞 To'liq video", f"edit:file_id:{kod}"), btn("🎬 Qisqa treyler", f"edit:qisqa:{kod}")],
    ]
    if has_qisqa:
        rows.append([btn("📣 E'lon kanaliga qayta joylash", f"repost:{kod}")])
    rows.append([btn("👁 Foydalanuvchidek ko'rish", f"see:{kod}"), btn("🗑 O'chirish", f"del:{kod}")])
    rows.append([btn("🔙 Ro'yxatga", "list:0"), btn("🛠 Panel", "ap:home")])
    return kb(rows)


def movie_item_label(r) -> str:
    """Ro'yxat tugmalari uchun qisqa va informativ matn."""
    extra = []
    if "avg_ball" in r.keys() and r["avg_ball"]:
        extra.append(f"⭐{r['avg_ball']:.1f}")
    if "korish" in r.keys() and r["korish"]:
        extra.append(f"👁{r['korish']}")
    suffix = f" ({' '.join(extra)})" if extra else ""
    max_nom = max(12, 42 - len(r["kod"]) - len(suffix))
    return f"{r['kod']} — {(r['nom'] or '')[:max_nom]}{suffix}"


def pagination_row(prefix: str, page: int, has_next: bool) -> list[InlineKeyboardButton]:
    nav = []
    if page > 0:
        nav.append(btn("⬅️ Oldingi", f"{prefix}:{page - 1}"))
    if has_next:
        nav.append(btn("Keyingi ➡️", f"{prefix}:{page + 1}"))
    return nav
