from .start_handler import start_handler
from .error_handler import error_handler
from .common_handler import message_handler
from .user_handler import (
    search_by_name_handler,
    search_by_genre_handler,
    search_by_year_handler,
    ai_assistant_handler,
    referral_handler
)
from .history_handler import history_handler
from .menu_handler import (
    movies_menu_handler,
    cabinet_menu_handler,
    back_to_main_handler,
    serial_handler,
    my_stats_handler,
)
from .top_handler import top_handler
from .stars_handler import pre_checkout_handler, successful_payment_handler, paysupport_handler
from .premium_handler import premium_handler, premium_callback, free_group_handler
from .support_handler import contact_admin_handler, advertise_handler, support_callback, support_input
from .inline_query_handler import inline_query_handler, inline_movie_command_handler
from .join_request_handler import channel_join_request_handler, channel_chat_member_handler
