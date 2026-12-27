import logging

from tortoise import Tortoise
from utils import DATABASE_URL

from telegram import BotCommand

logger = logging.getLogger(__name__)

TORTOISE_ORM = {
    "connections": {
        "default": DATABASE_URL
    },
    "apps": {
        "models": {
            "models": ["database", "aerich.models"],
            "default_connection": "default",
        }
    }
}

async def init_db():
    await Tortoise.init(config=TORTOISE_ORM)
    logger.info("✅ Database connected!")


async def ensure_search_index():
    """movie_name bo'yicha moslashuvchan (fuzzy) qidiruv uchun pg_trgm GIN index.

    `uz_normalize()` SQL funksiyasini yaratadi — u apostrof variantlarini
    (', ', ', ʻ, ʼ, `, ´, ʹ, ʺ) va registrni bir xillashtiradi, shuning uchun
    "po'lat", "po'lat" va "polat" endi bir xil so'z sifatida topiladi
    (foydalanuvchilar bu belgini turlicha yozgani sabab qidiruv ishlamay
    qolgan holatlarni tuzatadi — utils/search.py shu funksiyadan foydalanadi).

    Idempotent: indeks/extension/funksiya mavjud bo'lsa qayta yaratiladi
    yoki hech narsa qilinmaydi. Huquq yetishmasa (masalan, CREATE EXTENSION
    uchun) — faqat ogohlantiradi, ishni to'xtatmaydi.
    """
    conn = Tortoise.get_connection("default")

    # Uzbek apostrof/tirnoqcha variantlari: ' ' ' ʻ ʼ ` ´ ʹ ʺ
    apostrophe_chars = "'‘’ʻʼ`´ʹʺ"
    char_class = "[" + apostrophe_chars.replace("'", "''") + "]"

    try:
        await conn.execute_query("CREATE EXTENSION IF NOT EXISTS pg_trgm;")

        await conn.execute_query(
            f"""
            CREATE OR REPLACE FUNCTION uz_normalize(input text) RETURNS text
            LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
                SELECT regexp_replace(lower(trim(input)), '{char_class}', '', 'g');
            $$;
            """
        )

        # Eski, normalize qilinmagan indeks endi ishlatilmaydi.
        await conn.execute_query('DROP INDEX IF EXISTS idx_movie_name_trgm;')
        await conn.execute_query(
            'CREATE INDEX IF NOT EXISTS idx_movie_name_normalized_trgm '
            'ON "movie" USING gin (uz_normalize(movie_name) gin_trgm_ops);'
        )
        logger.info("✅ pg_trgm qidiruv indeksi (normalize bilan) tayyor")
    except Exception as e:
        logger.warning("⚠️ pg_trgm indeksini yaratib bo'lmadi (huquq yetishmasligi mumkin): %s", e)


async def ensure_schema():
    """Bazada yangi qo'shilgan ustunlarni (masalan channels.invite_link) tekshirish va yaratish."""
    conn = Tortoise.get_connection("default")
    try:
        await conn.execute_query('ALTER TABLE "channels" ADD COLUMN IF NOT EXISTS "invite_link" TEXT;')
        logger.info("✅ channels.invite_link ustuni tekshirildi/yaratildi")
    except Exception as e:
        logger.warning("⚠️ channels.invite_link ustunini tekshirishda xato: %s", e)

    try:
        exists = await conn.execute_query_dict(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'movie' AND column_name = 'is_series'"
        )
        if not exists:
            await conn.execute_query('ALTER TABLE "movie" ADD COLUMN "is_series" BOOLEAN NOT NULL DEFAULT FALSE;')
            # Faqat ustun YANGI yaratilganda (bir marta): qismli ota-kinolar serial deb belgilanadi.
            # Keyingi ishga tushirishlarda tegilmaydi, shuning uchun admin olib tashlagan belgi qaytib kelmaydi.
            await conn.execute_query(
                'UPDATE "movie" SET "is_series" = TRUE WHERE "parent_movie_id" IS NULL AND EXISTS '
                '(SELECT 1 FROM "movie" c WHERE c."parent_movie_id" = "movie"."movie_id")'
            )
            logger.info("✅ movie.is_series ustuni yaratildi va qismli kinolar belgilandi")
    except Exception as e:
        logger.warning("⚠️ movie.is_series ustunini tekshirishda xato: %s", e)

    try:
        await conn.execute_query('ALTER TABLE "movie" ADD COLUMN IF NOT EXISTS "parts_link" TEXT;')
        logger.info("✅ movie.parts_link ustuni tekshirildi/yaratildi")
    except Exception as e:
        logger.warning("⚠️ movie.parts_link ustunini tekshirishda xato: %s", e)

    try:
        # Taklif qilinganlarni sanash (Statistika, Taklif qilish) butun "user" jadvalini o'qimasligi uchun.
        # Qisman indeks: taklif bilan kelganlar oz, qolgan qatorlar indeksga kirmaydi.
        await conn.execute_query(
            'CREATE INDEX IF NOT EXISTS "idx_user_referred_by" ON "user" ("referred_by_id") '
            'WHERE "referred_by_id" IS NOT NULL;'
        )
        logger.info("✅ user.referred_by_id indeksi tekshirildi/yaratildi")
    except Exception as e:
        logger.warning("⚠️ user.referred_by_id indeksini yaratishda xato: %s", e)


async def post_init(application):
    await init_db()
    await ensure_schema()
    await ensure_search_index()

    # Bot komandalarini sozlash
    commands = [
        BotCommand("start", "🚀 Botni ishga tushirish"),
        BotCommand("history", "📜 Ko'rilganlar tarixi"),
        BotCommand("top", "🏆 Top reyting"),
    ]
    await application.bot.set_my_commands(commands)
