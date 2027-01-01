"""Kino kartasi (caption + tugmalar) uchun markazlashtirilgan yordamchilar.

Ilgari bir xil "kino kartasi" mantig'i bir nechta joyda (user_callbacks,
common_handler) nusxalangan edi. Endi hammasi shu modulda — bitta manba.
"""
import re
from html import escape
from urllib.parse import quote, urlparse

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from database import Movie, Rating
from database.user_model import USER_TYPE
from utils.settings import ADMIN_ID, MANAGER_ID

# Caption ichidagi tavsif uchun maksimal uzunlik
DESC_LIMIT = 400
# Shundan uzun tavsif bukiladigan iqtibosga (expandable blockquote) o'raladi: katta shriftli ekranlarda
# post juda uzun bo'lib ketmasin, kerak bo'lsa foydalanuvchi o'zi ochib o'qiydi. Qisqasi oddiy qoladi.
DESC_EXPAND_FROM = 200
PARTS_LINK_MAX = 500

# Ma'lumot yo'q bo'lganda ko'rsatiladigan matn
UNKNOWN = "Noma'lum"


def is_privileged(user, user_id: int) -> bool:
    """Foydalanuvchi admin/manager huquqiga egami?

    Eslatma: ``str(user.user_type) == 'admin'`` Python 3.11+ da ishlamaydi
    (``str(Enum)`` enum nomini qaytaradi), shu sababli enum bilan solishtiramiz.
    """
    if user is not None and user.user_type == USER_TYPE.ADMIN:
        return True
    return user_id in (ADMIN_ID, MANAGER_ID)


_PARENS_RE = re.compile(r"\s*\(([^()]*)\)")
_PART_LABEL_RE = re.compile(r"\d+\s*-?\s*(?:qism|fasl|mavsum|sezon)", re.IGNORECASE)


def uzbek_name(name: str) -> str:
    """"Kalmar o'yini (Squid Game)" → "Kalmar o'yini": qavsdagi inglizcha nom va yil olib tashlanadi.

    Qavsda qism/fasl raqami bo'lsa, u saqlanadi: "X (The X - 3-qism)" → "X (3-qism)".
    """
    def keep_part(match):
        label = _PART_LABEL_RE.search(match.group(1))
        return f" ({label.group(0)})" if label else ""

    short = " ".join(_PARENS_RE.sub(keep_part, name).replace("»", "").split())
    return short or name


def history_button_text(movie) -> str:
    """Kabinet → Tarix: faqat o'zbekcha nom (qism bo'lsa "N-qism · " bilan), yil va reytingsiz."""
    return f"{movie_icon(movie)} {part_prefix(movie)}{uzbek_name(movie.movie_name)}"


def parse_parts_link(text: str) -> str | None:
    """Admin kiritgan "qolgan qismlari" havolasini tekshirib, tozalab qaytaradi.

    "-" yoki "." — havolani olib tashlash (None). "t.me/..." boshiga https:// qo'shiladi.
    Noto'g'ri bo'lsa ValueError (xabari adminga ko'rsatiladi).
    """
    value = (text or "").strip()
    if value in ("-", "."):
        return None
    if value.lower().startswith("t.me/"):
        value = "https://" + value
    if not value.lower().startswith(("http://", "https://")) or any(ch.isspace() for ch in value):
        raise ValueError("Havola https:// yoki t.me/ bilan boshlanishi va bo'sh joysiz bo'lishi kerak.")
    if urlparse(value).netloc == "":
        raise ValueError("Havolada sayt manzili topilmadi.")
    if len(value) > PARTS_LINK_MAX:
        raise ValueError(f"Havola juda uzun (ko'pi bilan {PARTS_LINK_MAX} belgi).")
    return value


def part_prefix(movie: Movie) -> str:
    """Qism bo'lsa "7-qism · " (ota-kino bo'lmasa bo'sh).

    Qismlar ko'pincha bir xil nom bilan chiqadi (masalan, 8 ta "Saraning San'ati"), shuning uchun ro'yxatda
    qaysi biri qaysi qism ekanini faqat raqam ajratadi. Telegram uzun tugma matnini OXIRIDAN kesadi,
    shu sabab raqam boshiga qo'yiladi.
    """
    if movie.parent_movie_id and movie.part_number:
        return f"{movie.part_number}-qism · "
    return ""


def movie_icon(movie) -> str:
    """Ro'yxatlardagi belgi: VIP kino 👑, oddiysi 🎬."""
    return "👑" if getattr(movie, "is_vip", False) else "🎬"


async def is_vip_movie(movie) -> bool:
    """VIP belgisi ota-kinoda turadi: qismning o'zi ham, otasi ham tekshiriladi."""
    if movie.is_vip:
        return True
    return bool(movie.parent_movie_id) and await Movie.filter(movie_id=movie.parent_movie_id, is_vip=True).exists()


async def is_protected(movie, user, user_id: int) -> bool:
    """VIP kinoni boshqalarga uzatib/saqlab bo'lmaydi (protect_content). Adminlarga cheklov yo'q."""
    return not is_privileged(user, user_id) and await is_vip_movie(movie)


def movie_button_text(movie: Movie) -> str:
    """Kinolar ro'yxati (qidiruv, tarix, sahifalash) tugmasi matni — yagona format."""
    rating = f" ⭐ {movie.average_rating}" if movie.rating_count > 0 else ""
    return f"{movie_icon(movie)} {part_prefix(movie)}{movie.movie_name} ({movie.movie_year or '?'}){rating}"


async def get_child_parts(movie: Movie) -> list[Movie]:
    """Kinoning qism-bolalari (part_number bo'yicha tartiblangan)."""
    return await Movie.filter(parent_movie=movie).order_by("part_number")


async def movie_caption(movie: Movie) -> str:
    """Kino ma'lumotlari (HTML caption). Janr/davlatlarni o'zi yuklaydi."""
    genres = await movie.movie_genre.all().order_by("name")
    genres_text = ", ".join(g.name for g in genres) if genres else UNKNOWN

    countries = await movie.movie_country.all().order_by("name")
    countries_text = ", ".join(c.name for c in countries) if countries else UNKNOWN

    caption = (
        f"🎬 <b>{escape(movie.movie_name)}</b>\n\n"
        f"📅 <b>Yil:</b> {movie.movie_year or UNKNOWN}\n"
        f"🎭 <b>Janr:</b> {escape(genres_text)}\n"
        f"🌍 <b>Davlat:</b> {escape(countries_text)}\n"
        f"⏱ <b>Davomiylik:</b> {movie.duration_formatted}\n"
        f"📺 <b>Sifat:</b> {movie.movie_quality.value if movie.movie_quality else UNKNOWN}\n"
        f"🗣 <b>Til:</b> {movie.movie_language.value if movie.movie_language else UNKNOWN}\n"
        f"⭐ <b>Reyting:</b> {movie.average_rating}/5 ({movie.rating_count} ovoz)\n"
    )

    if movie.parts_link:
        caption += f'\n🔗 <a href="{escape(movie.parts_link)}">Qolgan qismlari</a>\n'

    if movie.movie_description:
        desc = movie.movie_description[:DESC_LIMIT]
        if len(movie.movie_description) > DESC_LIMIT:
            desc += "..."
        if len(desc) > DESC_EXPAND_FROM:
            caption += f"\n📝 <b>Tavsif:</b>\n<blockquote expandable>{escape(desc)}</blockquote>\n"
        else:
            caption += f"\n📝 <b>Tavsif:</b> {escape(desc)}\n"

    if movie.movie_code:
        caption += f"\n📥 <b>Kod:</b> <code>{movie.movie_code}</code>"

    return caption


def _share_button(movie: Movie, bot_username: str) -> InlineKeyboardButton:
    share_text = f"🎬 {movie.movie_name} kinosini tavsiya qilaman!\n\nBot orqali ko'rish:"
    share_url = (
        f"https://t.me/share/url?url=https://t.me/{bot_username}"
        f"?start={movie.movie_code}&text={quote(share_text)}"
    )
    return InlineKeyboardButton("↗️ Do'stlarga ulashish", url=share_url)


async def _part_nav_buttons(movie: Movie) -> list:
    """Qismli kino uchun oldingi/keyingi/ro'yxat navigatsiya tugmalari."""
    if not movie.parent_movie_id:
        # Parent (container) — bolalari bormi?
        child_count = await Movie.filter(parent_movie=movie).count()
        if child_count > 0:
            return [[InlineKeyboardButton("🔙 Qismlarga qaytish", callback_data=f"umovie_{movie.movie_id}")]]
        return []

    parent_id = movie.parent_movie_id
    parent = await Movie.get_or_none(movie_id=parent_id)
    if not parent:
        return []

    # Barcha qismlarni yig'ish (parent + children)
    all_parts = []
    if parent.file_id:
        all_parts.append(parent)  # parent o'zi 1-qism
    children = await Movie.filter(parent_movie_id=parent_id).order_by("part_number")
    all_parts.extend(children)

    current_idx = None
    for i, part in enumerate(all_parts):
        if part.movie_id == movie.movie_id:
            current_idx = i
            break

    if current_idx is None:
        return [[InlineKeyboardButton("🔙 Qismlarga qaytish", callback_data=f"umovie_{parent_id}")]]

    nav_row = []
    if current_idx > 0:
        prev_part = all_parts[current_idx - 1]
        nav_row.append(InlineKeyboardButton(f"⬅️ {current_idx}-qism", callback_data=f"uwatch_{prev_part.movie_id}"))

    nav_row.append(InlineKeyboardButton("📋 Qismlar", callback_data=f"umovie_{parent_id}"))

    if current_idx < len(all_parts) - 1:
        next_part = all_parts[current_idx + 1]
        nav_row.append(InlineKeyboardButton(f"➡️ {current_idx + 2}-qism", callback_data=f"uwatch_{next_part.movie_id}"))

    return [nav_row]


async def build_movie_card(movie: Movie, *, user, user_id: int, bot_username: str):
    """Bitta (qismsiz) kino uchun (caption, reply_markup) qaytaradi.

    Tugmalar: Baholash (agar baholamagan bo'lsa), Tahrirlash (admin),
    Ulashish (kod bor bo'lsa) va qism-navigatsiya.
    """
    caption = await movie_caption(movie)

    btns = []
    if not await Rating.exists(user=user, movie=movie):
        btns.append([InlineKeyboardButton("⭐ Baholash", callback_data=f"rate_movie_{movie.movie_id}")])

    if is_privileged(user, user_id):
        btns.append([InlineKeyboardButton("✏️ Tahrirlash", callback_data=f"edit_movie_{movie.movie_id}")])

    if movie.movie_code:
        btns.append([_share_button(movie, bot_username)])

    btns.extend(await _part_nav_buttons(movie))

    return caption, (InlineKeyboardMarkup(btns) if btns else None)


async def build_linked_series_card(movie: Movie, child_parts: list[Movie], *, user, user_id: int, bot_username: str):
    """Link asosidagi serial uchun (caption, reply_markup).

    Har bir qism uchun kanaldagi postga to'g'ridan-to'g'ri olib boruvchi
    ``url=`` tugma beriladi — bosilganda botdan hech narsa yuborilmaydi,
    Telegram foydalanuvchini kanalga o'zi olib boradi.
    """
    caption = await movie_caption(movie)

    btns = []
    if not await Rating.exists(user=user, movie=movie):
        btns.append([InlineKeyboardButton("⭐ Baholash", callback_data=f"rate_movie_{movie.movie_id}")])

    if is_privileged(user, user_id):
        btns.append([InlineKeyboardButton("✏️ Tahrirlash", callback_data=f"ls:view_{movie.movie_id}")])

    if movie.movie_code:
        btns.append([_share_button(movie, bot_username)])

    for part in child_parts:
        if not part.watch_url:
            continue
        btns.append([
            InlineKeyboardButton(f"▶️ {part.part_number}-qism", url=part.watch_url),
            InlineKeyboardButton("🚫 Ishlamayapti", callback_data=f"report_broken_{part.movie_id}"),
        ])

    return caption, (InlineKeyboardMarkup(btns) if btns else None)


async def send_linked_series_card(bot, chat_id: int, movie: Movie, child_parts: list[Movie], *, user, user_id: int, bot_username: str) -> None:
    """Link asosidagi serial kartasini yuboradi (rasm bo'lsa foto, bo'lmasa matn)."""
    caption, reply_markup = await build_linked_series_card(
        movie, child_parts, user=user, user_id=user_id, bot_username=bot_username
    )
    protect = await is_protected(movie, user, user_id)
    if movie.poster_file_id:
        await bot.send_photo(
            chat_id=chat_id, photo=movie.poster_file_id, caption=caption,
            parse_mode="HTML", reply_markup=reply_markup, protect_content=protect,
        )
    else:
        await bot.send_message(
            chat_id=chat_id, text=caption, parse_mode="HTML", reply_markup=reply_markup, protect_content=protect,
        )


def build_parts_list_card(movie: Movie, child_parts: list[Movie], *, is_admin: bool = False):
    """Qismli kino uchun (text, reply_markup) — qism tanlash ro'yxati.

    ``is_admin`` bo'lsa, oxiriga admin/manager uchun "➕ Qism qo'shish" tugmasi
    qo'shiladi — bu kino qo'shish oqimini (edit_movie_handler) to'g'ridan-to'g'ri
    videoni so'rash bosqichidan boshlab ishga tushiradi.
    """
    all_parts = []
    if movie.file_id:
        all_parts.append((movie, "1-qism"))
    for part in child_parts:
        all_parts.append((part, f"{part.part_number}-qism"))

    text = (
        f"🎬 <b>{escape(movie.movie_name)}</b>\n\n"
        f"📀 <b>Qismlar soni:</b> {len(all_parts)} ta\n\n"
        f"👇 Qaysi qismni ko'rmoqchisiz?"
    )

    rows, row = [], []
    for part_movie, label in all_parts:
        row.append(InlineKeyboardButton(f"▶️ {label}", callback_data=f"uwatch_{part_movie.movie_id}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    if is_admin:
        rows.append([InlineKeyboardButton("➕ Qism qo'shish", callback_data=f"add_part_direct_{movie.movie_id}")])

    return text, InlineKeyboardMarkup(rows)
