import logging
import re

from admins import get_channels
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, ChatJoinRequestHandler,
    ChatMemberHandler, InlineQueryHandler, MessageHandler, PreCheckoutQueryHandler, TypeHandler, filters,
)
from telegram import Update

from handlers import *
from callbacks import *
from admins import *
from database import post_init
from utils import ADMIN_ID, BOT_TOKEN, apply_redis_patch
from utils import (
    BTN_MOVIES, BTN_SERIAL, BTN_SERIAL_OLD, BTN_CABINET, BTN_BACK_MAIN, BTN_MY_STATS, BTN_HISTORY,
    BTN_BY_NAME, BTN_BY_GENRE, BTN_BY_YEAR, BTN_TOP, BTN_AI, BTN_REFERRAL,
    BTN_PREMIUM, BTN_PREMIUM_OLD, BTN_FREE_GROUP, BTN_CONTACT, BTN_ADS,
)
from services.panel import panel_handler
from services.premium import register_premium_jobs
from services.server_monitor import server_status_handler, register_monitor_jobs
from services.shutdown_mode import (
    CONFIRM_PATTERN, maintenance_guard, shutdown_command_handler, shutdown_confirm_handler,
)
from utils.cache import register_channel_cache_signals
from utils.flood_guard import flood_guard
from utils.tg_request import make_request
from utils.shutdown_guard import hold_if_shutdown

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
# httpx har so'rovda URL'ni (ichida BOT_TOKEN bor) INFO darajasida yozadi — loglarda token oshkor bo'lmasin
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

CONCURRENT_UPDATES = 16

# /shutdown qulfi bor bo'lsa bot Telegram'ga ulanmaydi (qayta ishga tushsa ham)
hold_if_shutdown("bot")

apply_redis_patch()


async def _post_init(application):
    await post_init(application)
    register_channel_cache_signals()
    if application.job_queue:
        await reschedule_backup_job(application.job_queue)
        register_monitor_jobs(application.job_queue)
        register_premium_jobs(application.job_queue)


def main():
    # concurrent_updates: standartda update'lar bittalab ketma-ket qayta ishlanadi — bitta sekin handler
    # (Telegram'ga ~100 ms so'rov) hamma foydalanuvchini kutdiradi. Endi bir vaqtda CONCURRENT_UPDATES tagacha.
    bot = (
        Application.builder()
        .token(BOT_TOKEN)
        .request(make_request())
        .concurrent_updates(CONCURRENT_UPDATES)
        .post_init(_post_init)
        .build()
    )

    bot.add_handler(CommandHandler('start', start_handler))
    bot.add_handler(CommandHandler("kino", inline_movie_command_handler))
    bot.add_handler(CommandHandler("admin", admin_handler))
    bot.add_handler(CommandHandler("history", history_handler))
    bot.add_handler(CommandHandler("top", top_handler))
    bot.add_handler(CommandHandler("paysupport", paysupport_handler, filters=filters.ChatType.PRIVATE))
    # To'lov ConversationHandler'lardan oldin turadi: admin/foydalanuvchi suhbat holatida bo'lsa ham yo'qolmaydi
    bot.add_handler(PreCheckoutQueryHandler(pre_checkout_handler))
    bot.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, successful_payment_handler))
    bot.add_handler(CommandHandler(["server", "status", "aws"], server_status_handler, filters=filters.ChatType.PRIVATE))
    bot.add_handler(CommandHandler("panel", panel_handler, filters=filters.ChatType.PRIVATE))

    # Spam himoyasi: hamma narsadan oldin, bitta amalning haddan tashqari tez takrori shu yerda to'xtaydi
    bot.add_handler(TypeHandler(Update, flood_guard), group=-3)
    # Yakuniy to'xtatish: guard va tasdiq boshqa handlerlardan oldin (manfiy group) ishlaydi
    bot.add_handler(TypeHandler(Update, maintenance_guard), group=-2)
    bot.add_handler(MessageHandler(
        filters.User(ADMIN_ID) & filters.TEXT & filters.ChatType.PRIVATE & filters.Regex(CONFIRM_PATTERN),
        shutdown_confirm_handler,
    ), group=-1)
    # Adminga murojaat: rasm/fayl ham kutiladi, shuning uchun qolgan hamma handlerdan oldin qaraladi
    bot.add_handler(MessageHandler(
        (filters.TEXT | filters.PHOTO | filters.VIDEO | filters.Document.ALL | filters.VOICE | filters.AUDIO
         | filters.VIDEO_NOTE | filters.Sticker.ALL) & filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE,
        support_input,
    ), group=-1)
    bot.add_handler(CommandHandler("shutdown", shutdown_command_handler, filters=filters.ChatType.PRIVATE))
    bot.add_handler(InlineQueryHandler(inline_query_handler))
    bot.add_handler(ChatJoinRequestHandler(channel_join_request_handler))
    bot.add_handler(ChatMemberHandler(channel_chat_member_handler, ChatMemberHandler.CHAT_MEMBER))

    bot.add_handler(add_movie_conf_handler)
    bot.add_handler(quick_add_movie_handler)
    bot.add_handler(edit_movie_handler)
    bot.add_handler(linked_series_add_handler)
    bot.add_handler(linked_series_edit_handler)
    bot.add_handler(broadcast_conv_handler)

    # ConversationHandler'lardan keyin — ular o'zining faol suhbatini /cancel
    # bilan birga o'zi ushlab qoladi, bu yerga faqat ConversationHandler'siz
    # oddiy "state" oqimlari (genre/country/manager/kanal/referral-lookup) uchun yetib keladi.
    bot.add_handler(CommandHandler("cancel", cancel_state_handler))

    # Admin handlers
    # Admin handlers - Only Private
    # Tahrirlangan xabarlar (edited_message) yangi buyruq sifatida qayta ishlanmasin
    private_filter = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE

    bot.add_handler(MessageHandler(filters.Regex(r"🔐 Admin panel") & private_filter, admin_handler))
    bot.add_handler(MessageHandler(filters.Regex(r"📢 Janrlar") & private_filter, get_genres))
    bot.add_handler(MessageHandler(filters.Regex(r"🌏 Davlatlar") & private_filter, get_countries))
    bot.add_handler(MessageHandler(filters.Regex(r"👤 Managerlar") & private_filter, get_managers))
    bot.add_handler(MessageHandler(filters.Regex(r"🎬 Kinolar") & private_filter, get_movies))
    bot.add_handler(MessageHandler(filters.Regex(r"🔗 Link seriallar") & private_filter, ls_list_handler))
    bot.add_handler(MessageHandler(filters.Regex(r"📢 Kanallar") & private_filter, get_channels))
    bot.add_handler(MessageHandler(filters.Regex(r"📊 Statistika") & private_filter, statistics_handler))
    bot.add_handler(MessageHandler(filters.Regex(r"🔍 Tekshirish") & private_filter, file_check_handler))
    bot.add_handler(MessageHandler(filters.Regex(r"💾 Zaxira nusxa") & private_filter, backup_menu_handler))
    bot.add_handler(MessageHandler(filters.Regex(r"👑 VIP sozlamalari|💎 Premium sozlamalari") & private_filter, premium_admin_handler))
    bot.add_handler(MessageHandler(filters.StatusUpdate.CHAT_SHARED & private_filter, premium_chat_shared_handler))
    bot.add_handler(MessageHandler(filters.Regex(r"🔙 Ortga") & private_filter, admin_back_handler))

    # User handlers - Only Private
    # Asosiy menyu (🍿 Kinolar / 📺 Seriallar / 👤 Kabinet ...) va ichki menyular — tugma matnlari utils/user_btns.py da
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_MOVIES)) & private_filter, movies_menu_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_SERIAL)) & private_filter, serial_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_SERIAL_OLD)) & private_filter, serial_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_CABINET)) & private_filter, cabinet_menu_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_BACK_MAIN)) & private_filter, back_to_main_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_MY_STATS)) & private_filter, my_stats_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_HISTORY)) & private_filter, history_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_BY_NAME)) & private_filter, search_by_name_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_BY_GENRE)) & private_filter, search_by_genre_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_BY_YEAR)) & private_filter, search_by_year_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_TOP)) & private_filter, top_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_AI)) & private_filter, ai_assistant_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_REFERRAL)) & private_filter, referral_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_PREMIUM)) & private_filter, premium_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_PREMIUM_OLD)) & private_filter, premium_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_FREE_GROUP)) & private_filter, free_group_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_CONTACT)) & private_filter, contact_admin_handler))
    bot.add_handler(MessageHandler(filters.Regex(re.escape(BTN_ADS)) & private_filter, advertise_handler))

    bot.add_handler(MessageHandler(filters.Document.ALL & ~filters.FORWARDED & private_filter, restore_receive_file_handler))
    bot.add_handler(MessageHandler((filters.TEXT | filters.FORWARDED) & ~filters.COMMAND & private_filter, message_handler))

    # Callbacks
    bot.add_handler(CallbackQueryHandler(ls_list_page_callback, pattern=r"^ls:list_page_"))
    bot.add_handler(CallbackQueryHandler(movie_callback, pattern=r"^movie_"))
    bot.add_handler(CallbackQueryHandler(genre_callback, pattern=r"^genre_"))
    bot.add_handler(CallbackQueryHandler(country_callback, pattern=r"^country_"))
    bot.add_handler(CallbackQueryHandler(manager_callback, pattern=r"^manager_"))
    bot.add_handler(CallbackQueryHandler(channel_callback, pattern=r"^channel_"))
    bot.add_handler(CallbackQueryHandler(statistics_callback, pattern=r"^stats_"))
    bot.add_handler(CallbackQueryHandler(user_callback, pattern=r"^(ugenre_|uyear_|upage_|umovie_|uwatch_|user_back|noop|rate_movie_|set_rating_|cancel_rating_|uhistory_page_|utop_page_|utop_filter_|share_movie_|report_broken_)"))
    bot.add_handler(CallbackQueryHandler(check_subscription_callback, pattern=r"^check_subscription$"))
    bot.add_handler(CallbackQueryHandler(backup_download_callback, pattern=r"^backup_download$"))
    bot.add_handler(CallbackQueryHandler(backup_restore_start_callback, pattern=r"^backup_restore_start$"))
    bot.add_handler(CallbackQueryHandler(backup_restore_cancel_callback, pattern=r"^backup_restore_cancel$"))
    bot.add_handler(CallbackQueryHandler(restore_confirm_callback, pattern=r"^backup_restore_(confirm|reject)$"))
    bot.add_handler(CallbackQueryHandler(backup_settings_callback, pattern=r"^backup_settings"))
    bot.add_handler(CallbackQueryHandler(premium_callback, pattern=r"^prem_"))
    bot.add_handler(CallbackQueryHandler(support_callback, pattern=r"^sup_"))
    bot.add_handler(CallbackQueryHandler(premium_admin_callback, pattern=r"^padm_"))
    bot.add_handler(CallbackQueryHandler(confirm_callback, pattern=r"^(confirm_|reject)"))

    bot.add_error_handler(error_handler)

    if not bot.job_queue:
        logger.warning("⚠️ JobQueue mavjud emas (APScheduler o'rnatilmagan?) — avtomatik zaxira ishlamaydi")

    bot.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
