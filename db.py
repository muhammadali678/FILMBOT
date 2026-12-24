import difflib
import os
import re
import sqlite3
import threading

DB_PATH = os.getenv("DB_PATH", "kino.db")
LOCK = threading.Lock()

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.execute("PRAGMA journal_mode=WAL;")
db.execute("PRAGMA busy_timeout=5000;")

SCHEMA = """
CREATE TABLE IF NOT EXISTS kino (
    kod TEXT PRIMARY KEY,
    file_id TEXT,
    nom TEXT,
    info TEXT,
    korish INTEGER DEFAULT 0,
    src_chat INTEGER,
    src_msg INTEGER,
    qisqa TEXT,
    janr TEXT,
    file_type TEXT DEFAULT 'video',
    sana TEXT
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    sana TEXT DEFAULT CURRENT_DATE,
    ref_by INTEGER,
    ism TEXT,
    username TEXT,
    is_active INTEGER DEFAULT 1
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
    nom TEXT PRIMARY KEY,
    post INTEGER DEFAULT 0,
    havola TEXT,
    sarlavha TEXT,
    tur TEXT,
    chat_id INTEGER
);
CREATE TABLE IF NOT EXISTS korgan (
    user_id INTEGER,
    nom TEXT,
    PRIMARY KEY (user_id, nom)
);
CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY,
    ism TEXT,
    username TEXT
);
CREATE TABLE IF NOT EXISTS baza (
    chat_id INTEGER PRIMARY KEY,
    nom TEXT
);
CREATE TABLE IF NOT EXISTS banned (
    id INTEGER PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS zayavka (
    user_id INTEGER,
    kanal TEXT,
    chat_id INTEGER,
    sana TEXT DEFAULT CURRENT_DATE,
    PRIMARY KEY (user_id, kanal)
);
"""

# Eski bazalarga xavfsiz qo'shiladigan ustunlar (hech qanday ma'lumot o'chirilmaydi)
MIGRATIONS = (
    ("kino", "src_chat", "INTEGER"),
    ("kino", "src_msg", "INTEGER"),
    ("kino", "qisqa", "TEXT"),
    ("kino", "janr", "TEXT"),
    ("kino", "file_type", "TEXT DEFAULT 'video'"),
    ("kino", "sana", "TEXT"),
    ("kanal", "post", "INTEGER DEFAULT 0"),
    ("kanal", "havola", "TEXT"),
    ("kanal", "sarlavha", "TEXT"),
    ("kanal", "tur", "TEXT"),
    ("kanal", "chat_id", "INTEGER"),
    ("zayavka", "chat_id", "INTEGER"),
    ("users", "ref_by", "INTEGER"),
    ("users", "ism", "TEXT"),
    ("users", "username", "TEXT"),
    ("users", "is_active", "INTEGER DEFAULT 1"),
    ("admins", "ism", "TEXT"),
    ("admins", "username", "TEXT"),
)


def init_db():
    """Jadvallarni yaratadi va eski kino.db bazalarini ma'lumot yo'qotmasdan yangilaydi."""
    with LOCK:
        db.executescript(SCHEMA)
        existing_cols = {}
        for table, col, col_def in MIGRATIONS:
            if table not in existing_cols:
                rows = db.execute(f"PRAGMA table_info({table})").fetchall()
                existing_cols[table] = {r["name"] for r in rows}
            if col not in existing_cols[table]:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
                existing_cols[table].add(col)
        # Eski kinolar uchun file_type bo'sh bo'lsa 'video' qilib qo'yamiz
        db.execute("UPDATE kino SET file_type='video' WHERE file_type IS NULL OR file_type=''")
        db.execute("UPDATE users SET is_active=1 WHERE is_active IS NULL")
        db.execute("UPDATE kanal SET post=0 WHERE post IS NULL")
        db.commit()


def query_one(q: str, *p):
    with LOCK:
        return db.execute(q, p).fetchone()


def query_all(q: str, *p):
    with LOCK:
        return db.execute(q, p).fetchall()


def execute(q: str, *p) -> int:
    with LOCK:
        cur = db.execute(q, p)
        db.commit()
        return cur.rowcount


def execute_many_tx(queries):
    """Bir nechta yozuv so'rovini bitta xavfsiz tranzaksiyada bajaradi."""
    with LOCK:
        for q, p in queries:
            db.execute(q, p)
        db.commit()


def is_admin_id(uid: int, owner_id: int) -> bool:
    if uid == owner_id:
        return True
    return bool(query_one("SELECT 1 FROM admins WHERE id=?", uid))


def is_banned(uid: int) -> bool:
    return bool(query_one("SELECT 1 FROM banned WHERE id=?", uid))


def upsert_user(uid: int, ism: str | None = None, username: str | None = None,
                ref_by: int | None = None) -> bool:
    """Foydalanuvchini qo'shadi yoki ma'lumotini yangilaydi. Yangi bo'lsa True qaytaradi."""
    with LOCK:
        row = db.execute("SELECT id, ref_by, ism, username, is_active FROM users WHERE id=?", (uid,)).fetchone()
        clean_name = (ism or "").strip()[:80] or None
        clean_un = (username or "").strip()[:64] or None
        if row is None:
            db.execute(
                "INSERT INTO users (id, ref_by, ism, username, is_active) VALUES (?, ?, ?, ?, 1)",
                (uid, ref_by, clean_name, clean_un),
            )
            db.commit()
            return True
        if (clean_name and clean_name != row["ism"]) or (clean_un != row["username"]) or row["is_active"] != 1:
            db.execute(
                "UPDATE users SET ism=COALESCE(?, ism), username=?, is_active=1 WHERE id=?",
                (clean_name, clean_un if clean_un is not None else row["username"], uid),
            )
            db.commit()
        return False


def kino_reyting(kod: str) -> tuple[float, int]:
    r = query_one("SELECT AVG(ball) a, COUNT(*) n FROM baho WHERE kod=?", kod)
    if not r or not r["n"]:
        return 0.0, 0
    return float(r["a"] or 0.0), int(r["n"])


def is_saved(uid: int, kod: str) -> bool:
    return bool(query_one("SELECT 1 FROM saqlangan WHERE user_id=? AND kod=?", uid, kod))


def rename_kino_code(old_kod: str, new_kod: str) -> None:
    """Kino kodini barcha bog'liq jadvallarda xavfsiz almashtiradi."""
    execute_many_tx([
        ("UPDATE kino SET kod=? WHERE kod=?", (new_kod, old_kod)),
        ("UPDATE baho SET kod=? WHERE kod=?", (new_kod, old_kod)),
        ("UPDATE saqlangan SET kod=? WHERE kod=?", (new_kod, old_kod)),
    ])


def delete_kino(kod: str) -> None:
    execute_many_tx([
        ("DELETE FROM baho WHERE kod=?", (kod,)),
        ("DELETE FROM saqlangan WHERE kod=?", (kod,)),
        ("DELETE FROM kino WHERE kod=?", (kod,)),
    ])


def backup_db(path: str = "zaxira.db") -> str:
    """SQLite bazaning toza nusxasini yaratadi."""
    with LOCK:
        dst = sqlite3.connect(path)
        try:
            with dst:
                db.backup(dst)
        finally:
            dst.close()
    return path


def restore_db(src_path: str) -> int:
    """Zaxira bazani tekshirib, joriy bazani xavfsiz almashtiradi va migratsiya qiladi."""
    src = sqlite3.connect(src_path)
    try:
        chk = src.execute("PRAGMA integrity_check").fetchone()
        if not chk or chk[0] != "ok":
            raise ValueError("Zaxira fayli shikastlangan.")
        tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "kino" not in tables:
            raise ValueError("Bu kino bot zaxira fayli emas ('kino' jadvali topilmadi).")
        count = int(src.execute("SELECT COUNT(*) FROM kino").fetchone()[0])
        with LOCK:
            with src:
                src.backup(db)
    finally:
        src.close()
    init_db()
    return count


def close_db():
    with LOCK:
        db.close()


# --- QIDIRUV YORDAMCHILARI ---
_KIR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "x", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu",
    "я": "ya", "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h",
}


def norm(t: str | None) -> str:
    """Kichik harf, kirill -> lotin, o'/g' belgilari va tinish belgilarisiz."""
    t = (t or "").lower()
    for a in "ʻʼ'`’‘":
        t = t.replace(a, "")
    t = "".join(_KIR.get(ch, ch) for ch in t)
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", t).split())


def qidiruv_bahosi(q: str, kod: str, nom: str, janr: str = "") -> float:
    n = norm(q)
    if not n:
        return 0.0
    if q.strip().lower() == kod.lower():
        return 4.0
    nn = norm(nom)
    if n == norm(janr) and janr:
        return 2.5
    if n in nn:
        return 2.0 + len(n) / max(len(nn), 1)
    ball = difflib.SequenceMatcher(None, n, nn).ratio()
    for w in nn.split():
        ball = max(ball, difflib.SequenceMatcher(None, n, w).ratio())
    return ball if ball >= 0.62 else 0.0


def qidir(q: str, limit: int = 20):
    """Kino nomi, kodi va janri bo'yicha aqlli qidiruv."""
    rows = query_all(
        """SELECT k.kod, k.nom, k.janr, k.korish,
                  COALESCE(AVG(b.ball), 0) AS avg_ball,
                  COUNT(b.ball) AS baho_soni
           FROM kino k
           LEFT JOIN baho b ON b.kod = k.kod
           GROUP BY k.kod"""
    )
    natija = []
    for r in rows:
        b = qidiruv_bahosi(q, r["kod"], r["nom"] or "", r["janr"] or "")
        if b:
            natija.append((b, r["korish"] or 0, r))
    natija.sort(key=lambda x: (-x[0], -x[1]))
    return [r for _, _, r in natija[:limit]]

def add_zayavka(uid: int, kanal_key: str, chat_id: int | None = None) -> None:
    execute(
        """INSERT INTO zayavka (user_id, kanal, chat_id) VALUES (?, ?, ?)
           ON CONFLICT(user_id, kanal) DO UPDATE SET chat_id=COALESCE(excluded.chat_id, zayavka.chat_id)""",
        uid, kanal_key, chat_id,
    )


def has_zayavka(uid: int, kanal_key: str, chat_id: int | None = None) -> bool:
    if chat_id is not None:
        return bool(
            query_one(
                "SELECT 1 FROM zayavka WHERE user_id=? AND (kanal=? OR chat_id=?)",
                uid, kanal_key, chat_id,
            )
        )
    return bool(query_one("SELECT 1 FROM zayavka WHERE user_id=? AND kanal=?", uid, kanal_key))


def delete_kanal_zayavka(kanal_key: str, chat_id: int | None = None) -> None:
    if chat_id is not None:
        execute_many_tx([
            ("DELETE FROM kanal WHERE nom=? OR chat_id=?", (kanal_key, chat_id)),
            ("DELETE FROM korgan WHERE nom=?", (kanal_key,)),
            ("DELETE FROM zayavka WHERE kanal=? OR chat_id=?", (kanal_key, chat_id)),
        ])
    else:
        execute_many_tx([
            ("DELETE FROM kanal WHERE nom=?", (kanal_key,)),
            ("DELETE FROM korgan WHERE nom=?", (kanal_key,)),
            ("DELETE FROM zayavka WHERE kanal=?", (kanal_key,)),
        ])
