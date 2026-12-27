"""💳 Karta kuzatuvchisi: karta egasining Telegram akkauntidan faqat HUMO va CardXabar bot xabarlarini o'qiydi.

Akkaunt admin panelidan ulanadi va uziladi (services/card_login.py). Zaxira yo'l: python cardwatch.py login (make card-login).

Sessiya fayli (state/card.session) akkauntga to'liq kirish beradi: hech kimga yuborilmaydi, git va image'ga tushmaydi.
"""
import asyncio
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

SESSION = Path(os.environ.get("CARD_SESSION", "/state/card")).with_suffix("")
SESSION_FILE = SESSION.with_suffix(".session")
LOGIN_FILE = SESSION.with_name(SESSION.name + "_login.session")  # paneldan kirish tugagunicha
LOGOUT_FILE = SESSION.with_suffix(".logout")                     # panel "uzish"ni so'radi
API_FILE = SESSION.with_name(SESSION.name + "_api.json")
CATCH_UP = timedelta(hours=24)  # o'chiq turgan vaqtda kelgan xabarlar shuncha orqaga qarab o'qiladi

logging.getLogger("telethon").setLevel(logging.WARNING)
logger = logging.getLogger("cardwatch")


def _private_file(path: Path) -> None:
    """Faylni boshidan 0600 bilan ochadi: ichida akkaunt kaliti bo'ladi."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    path.chmod(0o600)


def load_api() -> tuple[int, str] | None:
    """Panelda kiritilgan API kalit, bo'lmasa .env dagisi."""
    try:
        data = json.loads(API_FILE.read_text())
        return int(data["id"]), data["hash"]
    except (OSError, ValueError, KeyError):
        api_id, api_hash = os.environ.get("CARD_API_ID", ""), os.environ.get("CARD_API_HASH", "")
        return (int(api_id), api_hash) if api_id.isdecimal() and api_hash else None


def save_api(api_id: int, api_hash: str) -> None:
    _private_file(API_FILE)
    API_FILE.write_text(json.dumps({"id": api_id, "hash": api_hash}))


def make_client(session_file: Path):
    from telethon import TelegramClient
    api = load_api()
    if api is None:
        raise SystemExit("API kalit yo'q: botda «Karta to'lovi → API kalit» yoki .env dagi CARD_API_ID/CARD_API_HASH.")
    _private_file(session_file)
    return TelegramClient(str(session_file), *api, device_model="KinoBot card watcher")


async def login() -> None:
    from getpass import getpass

    import qrcode
    from telethon.errors import SessionPasswordNeededError

    client = make_client(LOGIN_FILE)
    await client.connect()
    if not await client.is_user_authorized():
        qr = await client.qr_login()
        while True:
            code = qrcode.QRCode(border=1)
            code.add_data(qr.url)
            code.print_ascii(invert=True)
            print("Karta egasi: Telegram → Sozlamalar → Qurilmalar → Qurilma ulash → shu QR kodni skanerlang.\n")
            try:
                await qr.wait()
                break
            except asyncio.TimeoutError:
                await qr.recreate()  # QR taxminan 30 soniyada eskiradi
            except SessionPasswordNeededError:
                await client.sign_in(password=getpass("Ikki bosqichli parol (ekranda ko'rinmaydi): "))
                break
    me = await client.get_me()
    await client.disconnect()
    os.replace(LOGIN_FILE, SESSION_FILE)
    print(f"✅ Ulandi: {me.first_name}. Kuzatuvchi bir daqiqa ichida o'zi boshlaydi.")


async def _logout(client, tell_admins) -> None:
    """Panel so'ragan uzish: sessiya Telegram'ning o'zida ham yopiladi, fayl o'chadi."""
    await client.log_out()
    SESSION_FILE.unlink(missing_ok=True)
    LOGOUT_FILE.unlink(missing_ok=True)
    await tell_admins("🔌 Karta akkaunti uzildi. Endi buyurtmalarni admin tasdiqlaydi.")


def is_bank_message(message, bank_ids: dict[int, str]) -> str | None:
    """Faqat bank botining o'zi yozgan xabar: chiquvchi va forward qilinganlar qabul qilinmaydi."""
    if message.out or message.fwd_from is not None:
        return None
    return bank_ids.get(message.sender_id or message.chat_id)


async def watch() -> None:
    from telegram import Bot
    from telethon import events
    from tortoise import Tortoise

    from database.init_db import TORTOISE_ORM
    from services.card_pay import BANK_BOTS, HEARTBEAT_KEY, HEARTBEAT_TTL, process_notice
    from utils.redis_manager import apply_redis_patch, r
    from utils.settings import ADMIN_ID, BOT_TOKEN, MANAGER_ID

    apply_redis_patch()  # xabarlar navbatga tushadi, ularni worker yuboradi
    bot = Bot(BOT_TOKEN)

    async def tell_admins(text):
        for admin_id in {ADMIN_ID, MANAGER_ID}:
            await bot.send_message(chat_id=admin_id, text=text)

    await Tortoise.init(config=TORTOISE_ORM)
    client = make_client(SESSION_FILE)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            # Egasi sessiyani uzgan: eski fayl bilan har daqiqa urinavermaymiz
            SESSION_FILE.rename(SESSION_FILE.with_suffix(".revoked"))
            await tell_admins("🔴 Karta akkaunti uzildi. Avtomatik to'lov to'xtadi, buyurtmalar qo'lda tasdiqlanadi. "
                              "Qayta ulash: Premium sozlamalari → Karta to'lovi.")
            return
        if LOGOUT_FILE.exists():
            await _logout(client, tell_admins)
            return

        bank_ids = {}
        for source, username in BANK_BOTS.items():
            entity = await client.get_entity(username)
            if getattr(entity, "bot", False):
                bank_ids[entity.id] = source

        lock = asyncio.Lock()

        async def handle(message):
            source = is_bank_message(message, bank_ids)
            if source is None:
                return
            async with lock:  # navbat bilan: jonli xabar va qayta o'qilgan nusxasi bir vaqtda ishlanmasin
                await handle_locked(source, message)

        async def handle_locked(source, message):
            for attempt in range(5):
                try:
                    result = await process_notice(bot, source, message.id, message.raw_text, message.date)
                    if result != "ignored":
                        logger.info("%s xabar #%s: %s", source, message.id, result)
                    return
                except Exception:
                    logger.exception("To'lov xabarini qayta ishlab bo'lmadi (%s #%s)", source, message.id)
                    await asyncio.sleep(2 ** attempt)
            await tell_admins(f"🚨 {source} xabari #{message.id} qayta ishlanmadi. To'lovni qo'lda tekshiring.")

        client.add_event_handler(lambda event: handle(event.message),
                                 events.NewMessage(incoming=True, chats=list(bank_ids)))

        since = datetime.now(timezone.utc) - CATCH_UP
        for bank_id in bank_ids:
            missed = [m async for m in client.iter_messages(bank_id, limit=200) if m.date >= since]
            for message in reversed(missed):
                await handle(message)

        logger.info("✅ Karta kuzatuvchisi ishga tushdi: %s", ", ".join(bank_ids.values()))
        while client.is_connected():
            # Haqiqiy so'rov: ulanish "osilib" qolgan bo'lsa belgi yangilanmaydi va bot qo'lda tasdiqlashga o'tadi
            await asyncio.wait_for(client.get_me(), timeout=30)
            await r.set(HEARTBEAT_KEY, "1", ex=HEARTBEAT_TTL)
            for _ in range(12):
                if LOGOUT_FILE.exists():
                    await _logout(client, tell_admins)
                    return
                await asyncio.sleep(5)
    finally:
        try:
            await r.delete(HEARTBEAT_KEY)
        finally:
            await client.disconnect()
            await Tortoise.close_connections()


def main() -> None:
    from utils.shutdown_guard import hold_if_shutdown
    hold_if_shutdown("cardwatch")
    while not SESSION_FILE.exists():
        LOGOUT_FILE.unlink(missing_ok=True)
        time.sleep(30)  # hali ulanmagan: og'ir kutubxonalarni yuklamasdan kutamiz
    try:
        asyncio.run(watch())
    except Exception:
        logger.exception("Karta kuzatuvchisi to'xtadi, konteyner uni qayta ishga tushiradi")
    # Shu jarayonda qayta boshlamaymiz: Redis/DB ulanishlari eski event loop'ga bog'langan. Docker toza qayta ochadi.
    time.sleep(20)


if __name__ == "__main__":
    logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
    if sys.argv[1:] == ["login"]:
        asyncio.run(login())
    else:
        main()
