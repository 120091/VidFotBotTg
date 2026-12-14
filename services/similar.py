"""Поиск повторов: сверка по размеру файла, разрешению, длительности и визуальному «отпечатку» превью (dHash).
Точное совпадение file_unique_id ловится отдельно; здесь — те же ролики/фото, пересжатые или чуть изменённые."""
import io

from database.db import conn_ctx, get_setting

try:
    from PIL import Image
except Exception:          # Pillow не установлен — работаем только по метаданным
    Image = None

META = ("file_size", "width", "height", "duration", "phash")


def dhash(data):
    """64-битный отпечаток картинки (hex) или None."""
    if Image is None:
        return None
    try:
        img = Image.open(io.BytesIO(data)).convert("L").resize((9, 8))
        px = list(img.getdata())
        bits = 0
        for row in range(8):
            for col in range(8):
                bits = (bits << 1) | (1 if px[row * 9 + col] > px[row * 9 + col + 1] else 0)
        return f"{bits:016x}"
    except Exception:
        return None


def distance(a, b):
    if not a or not b:
        return None
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def meta_of(message, file_type):
    """Метаданные из Telegram-сообщения (без скачивания)."""
    if file_type == "photo" and message.photo:
        p = message.photo[-1]
        return {"file_size": p.file_size, "width": p.width, "height": p.height, "duration": None}
    v = message.video or message.video_note
    if v:
        return {"file_size": getattr(v, "file_size", None), "width": getattr(v, "width", None) or getattr(v, "length", None),
                "height": getattr(v, "height", None) or getattr(v, "length", None), "duration": getattr(v, "duration", None)}
    return {}


async def preview_hash(bot, message, file_type):
    """Скачивает крошечное превью (≈10–40 КБ) и считает отпечаток."""
    if Image is None:
        return None
    thumb = None
    if file_type == "photo" and message.photo:
        thumb = message.photo[1] if len(message.photo) > 1 else message.photo[0]
    elif message.video and message.video.thumbnail:
        thumb = message.video.thumbnail
    elif message.video_note and message.video_note.thumbnail:
        thumb = message.video_note.thumbnail
    if not thumb:
        return None
    try:
        buf = io.BytesIO()
        await bot.download(thumb, destination=buf)
        return dhash(buf.getvalue())
    except Exception:
        return None


def score(a, b):
    """Сходство двух материалов 0..100 и список причин."""
    pts, why = 0, []
    d = distance(a.get("phash"), b.get("phash"))
    if d is not None:
        if d <= 4:
            pts += 60
            why.append(f"превью почти одинаковое (отличий {d}/64)")
        elif d <= 10:
            pts += 35
            why.append(f"превью похоже (отличий {d}/64)")
    same_dims = bool(a.get("width") and a.get("width") == b.get("width") and a.get("height") == b.get("height"))
    if same_dims:
        pts += 10
        why.append(f"то же разрешение {a['width']}×{a['height']}")
    sa, sb = a.get("file_size"), b.get("file_size")
    if sa and sb:
        diff = abs(sa - sb) / max(sa, sb)
        if diff <= 0.001:
            pts += 25
            why.append("вес совпадает точно")
        elif diff <= 0.01:
            pts += 15
            why.append("вес совпадает")
        elif diff <= 0.05:
            pts += 8
            why.append(f"вес близкий ({diff * 100:.0f}%)")
    da, db_ = a.get("duration"), b.get("duration")
    if da and db_:
        if abs(da - db_) <= 1:
            pts += 15 if same_dims else 8
            why.append("та же длительность")
        elif abs(da - db_) <= 3 and same_dims:
            pts += 6
            why.append("длительность близкая")
    return min(100, pts), why


def find(meta, file_type, exclude_id=None, limit=20000):
    """Ищет самый похожий материал в базе. → (id, score, reasons, status) или None."""
    thr = int(get_setting("dup_threshold") or 45)
    if thr <= 0:
        return None
    with conn_ctx() as c:
        rows = c.execute("""SELECT id, status, file_size, width, height, duration, phash FROM content
                            WHERE file_type = ? AND status IN ('approved','pending','hidden','rejected')
                            AND (phash IS NOT NULL OR file_size IS NOT NULL) ORDER BY id DESC LIMIT ?""",
                         (file_type, limit)).fetchall()
    best = None
    for r in rows:
        if exclude_id and r["id"] == exclude_id:
            continue
        s, why = score(meta, dict(r))
        if s >= thr and (best is None or s > best[1]):
            best = (r["id"], s, why, r["status"])
    return best


def note(found):
    """Текст для модератора."""
    if not found:
        return ""
    cid, s, why, status = found
    tag = " (ОТКЛОНЁННЫЙ ранее!)" if status == "rejected" else ""
    return (f"🔍 <b>Проверка на повтор:</b> похоже на #{cid}{tag} · сходство {s}%\n"
            f"▫️ " + "\n▫️ ".join(why))
