# Karta orqali avtomatik to'lov

Mijozga noyob summa beriladi (15 000 → 15 007 so'm). Pul tushganini `cardwatch` xizmati karta egasining Telegram
akkauntidagi **@HUMOcardbot** / **@CardXabarBot** xabaridan ko'radi va premiumni o'zi yoqadi.

## Ulash

1. Karta egasi o'z Telegramida @HUMOcardbot (Humo) yoki @CardXabarBot (Uzcard) ga kartasini ulaydi va xabarlarni yoqadi.
2. Karta egasi <https://my.telegram.org> → *API development tools* da ilova ochadi (`api_id`, `api_hash`).
3. Botda (faqat `ADMIN_ID`/`MANAGER_ID`) *💎 Premium sozlamalari → 💳 Karta to'lovi*:
   - *🔑 API kalit*: `api_id` va `api_hash` bitta xabarda (yoki serverda
     `bash scripts/card_keys.sh /root/kino_bot /root/kino_bot2`: chatga yozilmaydi, ikkala botga birdan tushadi);
   - *🔗 Akkauntni ulash*: chiqqan QR kodni karta egasi *Telegram → Sozlamalar → Qurilmalar → Qurilma ulash* orqali
     skanerlaydi. QR boshqa ekranda ochiq bo'lishi kerak. Ikki bosqichli parol bo'lsa, bot so'raydi;
   - karta raqami va egasining ismi.
4. "Avtomatik tasdiqlash: 🟢 ishlayapti" chiqishi kerak (1–2 daqiqa).

Zaxira yo'l: `.env` ga `CARD_API_ID`, `CARD_API_HASH` yozib, serverda `make card-login`.

## Ikki bot bitta kartada

Har birida alohida login qilinadi va noyob summa oralig'i **kesishmasligi** shart: 1-bot 1–10, 2-bot 11–20.
Aks holda bitta to'lov ikkala botda ham premium ochishi mumkin. 2-bot deploy: `make deploy SERVICES="bot worker cardwatch"`.

## Xavfsizlik

- `state/card.session` va `state/card_api.json` serverda 0600 huquq bilan turadi. Sessiya akkauntga to'liq kirish beradi. Hech kimga yubormang. Xizmatning o'zi faqat ikkita bank botini o'qiydi.
- Uzish: paneldagi *🔌 Akkauntni uzish* yoki karta egasi *Telegram → Qurilmalar* dan "KinoBot card watcher" ni o'chiradi. Bot adminlarga xabar beradi.

## Nosozlik

| Holat | Nima bo'ladi |
|---|---|
| Kuzatuvchi ishlamayapti | Buyurtmani admin tasdiqlaydi; qayta yongach oxirgi 24 soatdagi xabarlar o'qiladi |
| Mijoz tekis summa yuborgan | Adminga mos buyurtmalar tugma bo'lib keladi |
| Bank boti xabar shaklini o'zgartirgan | `services/card_pay.py::parse_notice` va `tests/test_card_pay.py` yangilanadi |
