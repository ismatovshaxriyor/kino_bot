from tortoise import fields, models


class PremiumSettings(models.Model):
    """Premium sozlamalari — bitta qatorli (singleton) jadval, hammasi admin paneldan o'zgartiriladi."""
    id = fields.IntField(pk=True)
    enabled = fields.BooleanField(default=False)          # yoqilmaguncha foydalanuvchi premiumni ko'rmaydi
    trial_minutes = fields.IntField(default=20)           # 0 = sinov yo'q
    referral_need = fields.IntField(default=1)            # nechta do'st uchun bonus beriladi
    referral_days = fields.IntField(default=2)            # 0 = bonus yo'q
    group_requires_sub = fields.BooleanField(default=True)  # premium guruhga kirishda kanallarga obuna shartmi
    card_enabled = fields.BooleanField(default=True)      # karta usuli (avto yoki admin orqali); o'chirilsa faqat Stars
    humo_card = fields.CharField(max_length=16, null=True)
    uzcard_card = fields.CharField(max_length=16, null=True)
    card_owner = fields.CharField(max_length=128, null=True)
    offset_min = fields.IntField(default=1)               # noyob summa: narxga shu oraliqdan so'm qo'shiladi
    offset_max = fields.IntField(default=20)
    contact = fields.CharField(max_length=64, null=True)  # admin username'i (@siz)
    ads_link = fields.TextField(null=True)                # "🗞 Reklama berish" bo'limidagi reklama kanali

    premium_chat_id = fields.BigIntField(null=True)
    premium_chat_title = fields.CharField(max_length=255, null=True)
    premium_chat_link = fields.TextField(null=True)       # "qo'shilish so'rovi" havolasi (so'rovni bot tasdiqlaydi)
    free_chat_id = fields.BigIntField(null=True)
    free_chat_title = fields.CharField(max_length=255, null=True)
    free_chat_link = fields.TextField(null=True)

    class Meta:
        table = "premium_settings"

    @classmethod
    async def get_settings(cls) -> "PremiumSettings":
        settings, _ = await cls.get_or_create(id=1)
        return settings


class PremiumPlan(models.Model):
    """Tarif: necha kun va necha so'm."""
    id = fields.IntField(pk=True)
    days = fields.IntField()
    price = fields.BigIntField()  # so'm, butun son
    stars = fields.IntField(null=True)  # Telegram Stars narxi (bo'sh bo'lsa Stars bilan sotilmaydi)

    class Meta:
        table = "premium_plan"


class PremiumOrder(models.Model):
    """Xarid. Kun va narx buyurtma paytidagi holatda saqlanadi — tarif keyin o'zgarsa ham buyurtma o'zgarmaydi."""
    PENDING, PAID, CANCELLED, REFUNDED = "pending", "paid", "cancelled", "refunded"
    REJECTED = "rejected"  # admin "Pul tushmagan" degan; pul keyin topilsa baribir to'langan bo'la oladi
    UNPAID = (PENDING, CANCELLED, REJECTED)

    id = fields.IntField(pk=True)
    user = fields.ForeignKeyField('models.User', related_name='premium_orders')
    days = fields.IntField()
    price = fields.BigIntField()
    stars = fields.IntField(null=True)  # Stars bilan to'langan bo'lsa (price = 0)
    pay_amount = fields.BigIntField(null=True)  # karta: narx + noyob qo'shimcha
    status = fields.CharField(max_length=16, default=PENDING)
    provider = fields.CharField(max_length=32, default="manual")
    external_id = fields.CharField(max_length=255, null=True, unique=True)  # to'lov tizimidagi tranzaksiya raqami
    created_at = fields.DatetimeField(auto_now_add=True)
    paid_at = fields.DatetimeField(null=True)

    class Meta:
        table = "premium_order"


class CardPayment(models.Model):
    """Karta botidan kelgan, buyurtmaga aloqador to'lov xabari (egasining shaxsiy o'tkazmalari saqlanmaydi)."""
    id = fields.IntField(pk=True)
    source = fields.CharField(max_length=16)
    message_id = fields.BigIntField()
    amount = fields.BigIntField()
    received_at = fields.DatetimeField()
    order_id = fields.IntField(null=True)
    reviewed = fields.BooleanField(default=False)  # adminlarga ko'rsatilgan

    class Meta:
        table = "card_payment"
        unique_together = ("source", "message_id")


class PremiumGrant(models.Model):
    """Berilgan har bir muddat tarixi: trial / referral / admin / order (manfiy: refund / revoke)."""
    id = fields.IntField(pk=True)
    user = fields.ForeignKeyField('models.User', related_name='premium_grants')
    source = fields.CharField(max_length=16)
    minutes = fields.IntField()
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "premium_grant"
