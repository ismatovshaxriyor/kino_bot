"""Foydalanuvchi ismi va username'ini bazada yangilab turish."""


async def refresh_profile(user, tg) -> None:
    """Telegram'dagi ism/username o'zgargan bo'lsa bazaga yozadi: aks holda adminga eski, ishlamaydigan @username boradi."""
    from database import User

    fresh = {"first_name": tg.first_name, "last_name": tg.last_name or None, "username": tg.username or None}
    changed = {k: v for k, v in fresh.items() if getattr(user, k) != v}
    if changed:
        await User.filter(telegram_id=user.telegram_id).update(**changed)
        for key, value in changed.items():
            setattr(user, key, value)
