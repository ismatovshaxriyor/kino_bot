"""Karta akkauntini paneldan ulash: QR, ikki bosqichli parol, bekor qilish va fayl huquqlari (soxta Telethon klienti)."""
import asyncio
import importlib
import stat
from types import SimpleNamespace

import pytest

cl = importlib.import_module("services.card_login")
cw = importlib.import_module("cardwatch")
pa = importlib.import_module("admins.premium_admin")
errors = pytest.importorskip("telethon.errors")


class Bot:
    def __init__(self):
        self.sent, self.photos, self.edits, self.deleted = [], 0, 0, 0

    async def send_photo(self, **k):
        assert k["protect_content"] and k["photo"].read(4) == b"\x89PNG"
        self.photos += 1
        return SimpleNamespace(message_id=1)

    async def edit_message_media(self, **k):
        self.edits += 1

    async def delete_message(self, **k):
        self.deleted += 1

    async def send_message(self, **k):
        self.sent.append(k["text"])


class Client:
    def __init__(self, waits):
        self.waits, self.url, self.logged_out, self.auth, self.passwords = list(waits), "tg://login?token=x", False, False, []

    async def connect(self): pass
    async def disconnect(self): pass
    def is_connected(self): return True
    async def is_user_authorized(self): return self.auth
    async def log_out(self): self.logged_out = True
    async def qr_login(self): return self
    async def recreate(self): pass
    async def get_me(self): return SimpleNamespace(first_name="Ali")

    async def wait(self):
        step = self.waits.pop(0)
        if step == "hang":
            await asyncio.sleep(60)
        if step is not None:
            raise step
        self.auth = True

    async def sign_in(self, password):
        self.passwords.append(password)
        if password != "to'g'ri ":
            raise errors.PasswordHashInvalidError(None)
        self.auth = True


@pytest.fixture
def state(tmp_path, monkeypatch):
    for name, file in (("SESSION_FILE", "card.session"), ("LOGIN_FILE", "card_login.session"),
                       ("LOGOUT_FILE", "card.logout"), ("API_FILE", "card_api.json")):
        monkeypatch.setattr(cw, name, tmp_path / file)
    monkeypatch.delenv("CARD_API_ID", raising=False)
    return tmp_path


def run_login(monkeypatch, client, during=None):
    def make(path):
        cw._private_file(path)
        return client
    monkeypatch.setattr(cw, "make_client", make)
    bot, user_data = Bot(), {}

    async def main():
        cl.start_login(SimpleNamespace(create_task=asyncio.create_task), bot, 5, user_data)
        if during:
            await during(user_data)
        await asyncio.wait([cl._task], timeout=5)
        assert cl._task.done()
    asyncio.run(main())
    return bot, user_data


def files(path):
    return sorted(p.name for p in path.iterdir())


def test_scan_after_refresh(state, monkeypatch):
    bot, _ = run_login(monkeypatch, Client([asyncio.TimeoutError(), None]))
    assert files(state) == ["card.session"] and stat.S_IMODE(cw.SESSION_FILE.stat().st_mode) == 0o600
    assert (bot.photos, bot.edits, bot.deleted) == (1, 1, 1) and "Ulandi: Ali" in bot.sent[-1]


def test_password_wrong_then_right(state, monkeypatch):
    client = Client([errors.SessionPasswordNeededError(None)])

    async def during(user_data):
        for word in ("xato", "to'g'ri "):
            while user_data.get("state") != cl.PASSWORD_STATE or not cl._password:
                await asyncio.sleep(0)
            user_data["state"] = None
            assert cl.give_password(word)
            await asyncio.sleep(0.01)
    bot, user_data = run_login(monkeypatch, client, during)
    assert client.passwords == ["xato", "to'g'ri "] and files(state) == ["card.session"]
    assert user_data["state"] is None and not any("xato" in t for t in bot.sent)


def test_cancel_and_failure_leave_nothing(state, monkeypatch):
    async def during(_):
        await asyncio.sleep(0.05)
        cl.stop_login()
    bot, _ = run_login(monkeypatch, Client(["hang"]), during)
    assert files(state) == [] and "bekor" in bot.sent[-1] and bot.deleted == 1
    bot, _ = run_login(monkeypatch, Client([RuntimeError("x")]))
    assert files(state) == [] and "Ulab bo'lmadi" in bot.sent[-1]
    assert not cl.give_password("kech")


def test_api_key_file_and_real_session_are_private(state):
    assert cw.load_api() is None
    cw.save_api(12345, "a" * 32)
    assert cw.load_api() == (12345, "a" * 32)

    async def real():
        cw.make_client(cw.LOGIN_FILE).session.close()
    asyncio.run(real())
    assert files(state) == ["card_api.json", "card_login.session"]
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in state.iterdir())


@pytest.mark.parametrize("action", ["card", "cardapi", "cardlogin", "cardout", "cardoutyes", "cardstop"])
def test_only_admin_and_manager(state, monkeypatch, action):
    called = []
    for name in ("start_login", "stop_login", "request_disconnect"):
        monkeypatch.setattr(cl, name, lambda *a, _n=name: called.append(_n))
    answers = []

    async def answer(*a, **k):
        answers.append(a)
    query = SimpleNamespace(data=f"padm_{action}", answer=answer)  # edit_message_text yo'q: chaqirilsa test yiqiladi
    update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=987654))
    asyncio.run(pa.premium_admin_callback(update, SimpleNamespace(user_data={})))
    assert "Ruxsat" in answers[0][0] and not called
