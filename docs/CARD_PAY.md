# Karta orqali avtomatik to'lov

Mijozga noyob summa beriladi (15 000 → 15 007 so'm). Pul tushganini `cardwatch` xizmati karta egasining Telegram
akkauntidagi **@HUMOcardbot** / **@CardXabarBot** xabaridan ko'radi va premiumni o'zi yoqadi.

## Ulash

1. Karta egasi o'z Telegramida @HUMOcardbot (Humo) yoki @CardXabarBot (Uzcard) ga kartasini ulaydi va xabarlarni yoqadi.
2. Karta egasi <https://my.telegram.org> → *API development tools* da ilova ochadi. `api_id` va `api_hash` serverdagi `.env` ga yoziladi:
   ```
   CARD_API_ID=1234567
   CARD_API_HASH=0123456789abcdef0123456789abcdef
   ```
3. Serverda: `make deploy`, keyin `make card-login`. Chiqqan QR kodni karta egasi
   *Telegram → Sozlamalar → Qurilmalar → Qurilma ulash* orqali skanerlaydi. Kod yuborish shart emas.
4. Botda *💎 Premium sozlamalari → 💳 Karta to'lovi*: karta raqami va egasining ismi kiritiladi.
   "Avtomatik tasdiqlash: 🟢 ishlayapti" chiqishi kerak.

## Ikki bot bitta kartada

Har birida alohida login qilinadi va noyob summa oralig'i **kesishmasligi** shart: 1-bot 1–10, 2-bot 11–20.
Aks holda bitta to'lov ikkala botda ham premium ochishi mumkin. 2-bot deploy: `make deploy SERVICES="bot worker cardwatch"`.

## Xavfsizlik

- `state/card.session` akkauntga to'liq kirish beradi. Hech kimga yubormang. Xizmatning o'zi faqat ikkita bank botini o'qiydi.
- Uzish: karta egasi *Telegram → Qurilmalar* dan "KinoBot card watcher" ni o'chiradi. Bot adminlarga xabar beradi.

## Nosozlik

| Holat | Nima bo'ladi |
|---|---|
| Kuzatuvchi ishlamayapti | Buyurtmani admin tasdiqlaydi; qayta yongach oxirgi 24 soatdagi xabarlar o'qiladi |
| Mijoz tekis summa yuborgan | Adminga mos buyurtmalar tugma bo'lib keladi |
| Bank boti xabar shaklini o'zgartirgan | `services/card_pay.py::parse_notice` va `tests/test_card_pay.py` yangilanadi |
