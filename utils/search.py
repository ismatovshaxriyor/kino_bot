"""Kino nomi bo'yicha pg_trgm asosidagi moslashuvchan (fuzzy) qidiruv.

Postgres tomonida `uz_normalize()` funksiyasi (database/init_db.py dagi
ensure_search_index() da yaratiladi) apostrof variantlarini
(', ', ', ʻ, ʼ, `, ´, ʹ, ʺ) va registrni bir xillashtiradi, shuning uchun
"po'lat", "po'lat" va "polat" bir xil so'z sifatida topiladi. Aniq substring
mos kelish natijalari trigram o'xshashlik darajasidan ustun qo'yib
saralanadi, shu bilan birga bir-ikkita harfi xato yozilgan so'zlar ham
(masalan "pulat" -> "po'lat") topiladi.
"""
import re

from tortoise import Tortoise

from utils.ttl_cache import AsyncTTLCache

SIMILARITY_THRESHOLD = 0.25

# "2-qism", "2 qism", "2qism", "qism 2", "3-qism" kabi qism-raqam
# iboralarini so'rovdan olib tashlash uchun. Qismlar bazada alohida Movie
# qatori bo'lib, movie_name'i ota-kino nomi bilan bir xil (part_number'da
# saqlanadi, nomida emas) — shuning uchun "Kino nomi 2-qism" deb qidirilsa,
# "2-qism" qismi olib tashlanmasa so'rov nomga mos kelmay qoladi.
_PART_SUFFIX_RE = re.compile(
    r"(?:\bqism\s*-?\s*\d+\b|\b\d+\s*-?\s*qism\b)", re.IGNORECASE
)


def _strip_part_suffix(query: str) -> str:
    """So'rovdan "N-qism" iborasini olib tashlaydi (qolgani bo'sh bo'lmasa)."""
    stripped = _PART_SUFFIX_RE.sub(" ", query)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    return stripped if stripped else query

# Qismlar odatda ota-kino nomini o'zgarissiz meros qiladi (create_part_movie_helper
# shunday yaratadi) — bunday qismlarni natijada alohida-alohida ko'rsatmaslik uchun
# ular chetlab o'tiladi (ota-kino allaqachon mos keladi). Lekin admin bitta qismga
# o'ziga xos nom bergan bo'lsa (masalan "Qasoskorlar 2: Altron Davri" — franshizaning
# alohida filmi), bu holda o'sha nom bo'yicha ham topilishi kerak — shuning uchun
# ota-kino bilan solishtirib, faqat nomi haqiqatan farq qiladigan qismlar qidiruvga
# o'z ID'si bilan qo'shiladi.
_FROM_CLAUSE = "FROM movie m LEFT JOIN movie p ON m.parent_movie_id = p.movie_id"
_WHERE_CLAUSE = """
    (m.parent_movie_id IS NULL OR m.movie_name <> p.movie_name)
    AND (
        uz_normalize(m.movie_name) ILIKE '%%' || uz_normalize(%s) || '%%'
        OR similarity(uz_normalize(m.movie_name), uz_normalize(%s)) > %s
    )
"""


# Qidiruv (count + saralangan select, similarity indeksdan foydalana olmaydi) parallel yuklamada tez sekinlashadi.
# Mashhur so'rovlar (ayniqsa inline) qisqa muddat keshlanadi; admin kino qo'shsa, yangilanish <= SEARCH_CACHE_TTL.
SEARCH_CACHE_TTL = 30  # soniya
_search_cache = AsyncTTLCache(ttl=SEARCH_CACHE_TTL, maxsize=500)


async def search_movie_ids(query: str, *, limit: int, offset: int = 0) -> tuple[list[int], int]:
    """Fuzzy qidiruvga mos kino id'larini (o'xshashlik bo'yicha saralangan) va jami sonini qaytaradi."""
    query = _strip_part_suffix(query)
    return await _search_cache.get_or_compute(
        (query.strip().lower(), limit, offset), lambda: _search_movie_ids_db(query, limit=limit, offset=offset)
    )


async def _search_movie_ids_db(query: str, *, limit: int, offset: int) -> tuple[list[int], int]:
    conn = Tortoise.get_connection("default")

    count_rows = await conn.execute_query_dict(
        f"SELECT COUNT(*) AS cnt {_FROM_CLAUSE} WHERE {_WHERE_CLAUSE}",
        [query, query, SIMILARITY_THRESHOLD],
    )
    total = count_rows[0]["cnt"] if count_rows else 0

    rows = await conn.execute_query_dict(
        f"""
        SELECT m.movie_id {_FROM_CLAUSE}
        WHERE {_WHERE_CLAUSE}
        ORDER BY
            (uz_normalize(m.movie_name) ILIKE '%%' || uz_normalize(%s) || '%%') DESC,
            similarity(uz_normalize(m.movie_name), uz_normalize(%s)) DESC,
            m.movie_name ASC,
            m.part_number ASC NULLS FIRST,
            m.movie_id ASC
        LIMIT %s OFFSET %s
        """,
        [query, query, SIMILARITY_THRESHOLD, query, query, limit, offset],
    )
    return [r["movie_id"] for r in rows], total


async def search_movies(query: str, *, limit: int, offset: int = 0):
    """Fuzzy qidiruv natijasidagi Movie obyektlarini (saralangan tartibda) va jami sonini qaytaradi."""
    from database import Movie

    ids, total = await search_movie_ids(query, limit=limit, offset=offset)
    if not ids:
        return [], total

    movies = await Movie.filter(movie_id__in=ids)
    by_id = {m.movie_id: m for m in movies}
    ordered = [by_id[i] for i in ids if i in by_id]
    return ordered, total
