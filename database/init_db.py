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

    # Xato yashirilmaydi: Movie so'rovlari bu ustunsiz umuman ishlamaydi
    await conn.execute_query('ALTER TABLE "movie" ADD COLUMN IF NOT EXISTS "is_vip" BOOLEAN NOT NULL DEFAULT FALSE;')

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

    await _ensure_premium_schema(conn)


async def _ensure_premium_schema(conn):
    """Premium ustun va jadvallari (idempotent). Xato yashirilmaydi: User modeli bu ustunlarsiz umuman ishlamaydi."""
    exists = await conn.execute_query_dict(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'user' AND column_name = 'premium_until'"
    )
    if not exists:
        # Bitta ALTER — ustunlar yo hammasi qo'shiladi, yo hech biri.
        # referral_rewarded: eski takliflar TRUE bo'ladi, aks holda ular uchun birdaniga bonus berilib ketardi;
        # keyin standart qiymat FALSE ga o'tkaziladi (yangi foydalanuvchilar uchun).
        await conn.execute_query(
            'ALTER TABLE "user" '
            'ADD COLUMN IF NOT EXISTS "premium_chat_id" BIGINT, '
            'ADD COLUMN IF NOT EXISTS "trial_used" BOOLEAN NOT NULL DEFAULT FALSE, '
            'ADD COLUMN IF NOT EXISTS "referral_rewarded" BOOLEAN NOT NULL DEFAULT TRUE, '
            'ADD COLUMN IF NOT EXISTS "referral_points" INT NOT NULL DEFAULT 0, '
            'ADD COLUMN IF NOT EXISTS "premium_until" TIMESTAMPTZ'
        )
    await conn.execute_query('ALTER TABLE "user" ALTER COLUMN "referral_rewarded" SET DEFAULT FALSE')
    for sql in (
        'CREATE TABLE IF NOT EXISTS "premium_settings" ('
        '"id" SERIAL PRIMARY KEY, "enabled" BOOLEAN NOT NULL DEFAULT FALSE, "trial_minutes" INT NOT NULL DEFAULT 20, '
        '"referral_need" INT NOT NULL DEFAULT 1, "referral_days" INT NOT NULL DEFAULT 2, '
        '"group_requires_sub" BOOLEAN NOT NULL DEFAULT TRUE, "contact" VARCHAR(64), '
        '"premium_chat_id" BIGINT, "premium_chat_title" VARCHAR(255), "premium_chat_link" TEXT, '
        '"free_chat_id" BIGINT, "free_chat_title" VARCHAR(255), "free_chat_link" TEXT)',
        'CREATE TABLE IF NOT EXISTS "premium_plan" ('
        '"id" SERIAL PRIMARY KEY, "days" INT NOT NULL, "price" BIGINT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS "premium_order" ('
        '"id" SERIAL PRIMARY KEY, "days" INT NOT NULL, "price" BIGINT NOT NULL, '
        '"status" VARCHAR(16) NOT NULL DEFAULT \'pending\', "provider" VARCHAR(32) NOT NULL DEFAULT \'manual\', '
        '"external_id" VARCHAR(255) UNIQUE, "created_at" TIMESTAMPTZ NOT NULL DEFAULT now(), "paid_at" TIMESTAMPTZ, '
        '"user_id" INT NOT NULL REFERENCES "user" ("id") ON DELETE CASCADE)',
        'CREATE INDEX IF NOT EXISTS "idx_premium_order_user" ON "premium_order" ("user_id")',
        'CREATE TABLE IF NOT EXISTS "premium_grant" ('
        '"id" SERIAL PRIMARY KEY, "source" VARCHAR(16) NOT NULL, "minutes" INT NOT NULL, '
        '"created_at" TIMESTAMPTZ NOT NULL DEFAULT now(), '
        '"user_id" INT NOT NULL REFERENCES "user" ("id") ON DELETE CASCADE)',
        'CREATE INDEX IF NOT EXISTS "idx_premium_grant_user" ON "premium_grant" ("user_id")',
        # Har daqiqalik "muddati tugaganlar" tekshiruvi butun "user" jadvalini o'qimasligi uchun
        'CREATE INDEX IF NOT EXISTS "idx_user_premium_member" ON "user" ("premium_until") '
        'WHERE "premium_chat_id" IS NOT NULL',
        # Telegram Stars
        'ALTER TABLE "premium_plan" ADD COLUMN IF NOT EXISTS "stars" INT',
        'ALTER TABLE "premium_order" ADD COLUMN IF NOT EXISTS "stars" INT',
        'ALTER TABLE "premium_order" ALTER COLUMN "external_id" TYPE VARCHAR(255)',
        # Karta orqali avtomatik to'lov
        'ALTER TABLE "premium_settings" ADD COLUMN IF NOT EXISTS "card_enabled" BOOLEAN NOT NULL DEFAULT TRUE, '
        'ADD COLUMN IF NOT EXISTS "humo_card" VARCHAR(16), ADD COLUMN IF NOT EXISTS "uzcard_card" VARCHAR(16), '
        'ADD COLUMN IF NOT EXISTS "card_owner" VARCHAR(128), '
        'ADD COLUMN IF NOT EXISTS "offset_min" INT NOT NULL DEFAULT 1, ADD COLUMN IF NOT EXISTS "offset_max" INT NOT NULL DEFAULT 20',
        'ALTER TABLE "premium_settings" ADD COLUMN IF NOT EXISTS "ads_link" TEXT',
        'ALTER TABLE "premium_order" ADD COLUMN IF NOT EXISTS "pay_amount" BIGINT',
        'CREATE UNIQUE INDEX IF NOT EXISTS "uidx_premium_order_pay_amount" ON "premium_order" ("pay_amount") '
        'WHERE "status" = \'pending\' AND "pay_amount" IS NOT NULL',
        'CREATE TABLE IF NOT EXISTS "card_payment" ("id" SERIAL PRIMARY KEY, "source" VARCHAR(16) NOT NULL, '
        '"message_id" BIGINT NOT NULL, "amount" BIGINT NOT NULL, "received_at" TIMESTAMPTZ NOT NULL, "order_id" INT, '
        '"reviewed" BOOLEAN NOT NULL DEFAULT FALSE, UNIQUE ("source", "message_id"))',
    ):
        await conn.execute_query(sql)
    logger.info("✅ Premium ustun va jadvallari tekshirildi/yaratildi")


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
