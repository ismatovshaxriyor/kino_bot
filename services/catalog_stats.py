"""🆓 Bepul guruh sahifasidagi katalog statistikasi.

Raqamlar bot bazasidan olinadi: Telegram botga guruhdagi eski xabarlarni o'qishga ruxsat bermaydi.
"""
from datetime import datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo

from tortoise import Tortoise, timezone

from utils.movie_card import uzbek_name
from utils.ttl_cache import AsyncTTLCache

TOP_SIZE = 5
NEW_DAYS = 30
_cache = AsyncTTLCache(ttl=600, maxsize=1)  # sahifani ko'pchilik birga ochsa ham baza 10 daqiqada bir marta hisoblaydi


def _num(value: int) -> str:
    return f"{value:,}".replace(",", " ")


async def _load() -> dict:
    conn = Tortoise.get_connection("default")
    counts = (await conn.execute_query_dict(
        """
        SELECT count(*) FILTER (WHERE parent_movie_id IS NULL AND NOT is_series) AS movies,
               count(*) FILTER (WHERE parent_movie_id IS NULL AND is_series)     AS series,
               count(*) FILTER (WHERE parent_movie_id IS NOT NULL)               AS parts,
               count(*) FILTER (WHERE created_at >= %s)                          AS fresh,
               (SELECT count(*) FROM usermoviehistory)                           AS views
        FROM movie
        """, [timezone.now() - timedelta(days=NEW_DAYS)],
    ))[0]
    # Qismlarning ko'rishlari ota-kinoga jamlanadi
    counts["top_viewed"] = await conn.execute_query_dict(
        """
        SELECT root.movie_name AS name, agg.total
        FROM (SELECT COALESCE(m.parent_movie_id, m.movie_id) AS root_id, count(*) AS total
              FROM usermoviehistory h JOIN movie m ON m.movie_id = h.movie_id GROUP BY 1) agg
        JOIN movie root ON root.movie_id = agg.root_id
        ORDER BY agg.total DESC, root.movie_id LIMIT %s
        """, [TOP_SIZE],
    )
    counts["longest"] = await conn.execute_query_dict(
        """
        SELECT root.movie_name AS name, count(*) AS total
        FROM movie part JOIN movie root ON root.movie_id = part.parent_movie_id
        WHERE root.is_series
        GROUP BY root.movie_id ORDER BY total DESC, root.movie_id LIMIT %s
        """, [TOP_SIZE],
    )
    counts["at"] = datetime.now(ZoneInfo("Asia/Tashkent"))
    return counts


async def get_catalog_stats() -> dict:
    return await _cache.get_or_compute("stats", _load)


def format_catalog(title: str, members: int | None, stats: dict) -> str:
    def top(rows, unit):
        return [f"{i}. {escape(uzbek_name(r['name']))} · <b>{_num(r['total'])}</b> {unit}" for i, r in enumerate(rows, 1)]

    lines = [f"🆓 <b>{escape(title)}</b>"]
    if members is not None:
        lines.append(f"👥 A'zolar: <b>{_num(members)}</b>")
    lines += ["", "<b>Botdagi katalog</b>",
              f"🍿 Kinolar: <b>{_num(stats['movies'])}</b>",
              f"📺 Seriallar: <b>{_num(stats['series'])}</b> ({_num(stats['parts'])} qism)",
              f"👀 Ko'rilgan: <b>{_num(stats['views'])}</b> marta"]
    if stats["fresh"]:
        lines.append(f"🆕 Oxirgi {NEW_DAYS} kunda qo'shildi: <b>{_num(stats['fresh'])}</b>")
    if stats["top_viewed"]:
        lines += ["", "🔥 <b>Eng ko'p ko'rilganlar</b>", *top(stats["top_viewed"], "marta")]
    if stats["longest"]:
        lines += ["", "🎞 <b>Eng uzun seriallar</b>", *top(stats["longest"], "qism")]
    lines += ["", f"<i>Yangilandi: {stats['at']:%d.%m.%Y, %H:%M}</i>"]
    return "\n".join(lines)
