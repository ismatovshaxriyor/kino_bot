import asyncio
from types import SimpleNamespace

import pytest

from utils.movie_card import DESC_EXPAND_FROM, movie_caption, parse_parts_link


# ---------- havolani tekshirish ----------

@pytest.mark.parametrize("raw, expected", [
    ("https://t.me/kdramma11_katalog/29/450", "https://t.me/kdramma11_katalog/29/450"),
    ("  https://t.me/c/2626178534/6718  ", "https://t.me/c/2626178534/6718"),
    ("t.me/kanal/12", "https://t.me/kanal/12"),
    ("http://example.com/a?b=1&c=2", "http://example.com/a?b=1&c=2"),
    ("-", None),
    (".", None),
])
def test_valid_links_and_clearing(raw, expected):
    assert parse_parts_link(raw) == expected


@pytest.mark.parametrize("raw", [
    "kanal posti", "ftp://x.uz/a", "https://", "javascript:alert(1)", "https://t.me/a b", "", "https://x.uz/" + "a" * 600,
])
def test_invalid_links_are_rejected(raw):
    with pytest.raises(ValueError):
        parse_parts_link(raw)


# ---------- karta ko'rinishi ----------

class _Rel:
    """movie.movie_genre.all().order_by(...) — await qilinadigan bo'sh ro'yxat."""
    def all(self):
        return self

    def order_by(self, *_):
        return self

    def __await__(self):
        async def f():
            return []
        return f().__await__()


def caption(**kw):
    m = dict(movie_name="Trigger", movie_year=2026, movie_genre=_Rel(), movie_country=_Rel(),
             duration_formatted="46min", movie_quality=None, movie_language=None, average_rating=4.55,
             rating_count=19, movie_description=None, movie_code=508, parts_link=None)
    m.update(kw)
    return asyncio.run(movie_caption(SimpleNamespace(**m)))


def test_link_is_shown_as_named_hyperlink_above_description():
    text = caption(parts_link="https://t.me/kdramma11_katalog/29/450?a=1&b=2", movie_description="Qisqa tavsif")
    assert '🔗 <a href="https://t.me/kdramma11_katalog/29/450?a=1&amp;b=2">Qolgan qismlari</a>' in text
    assert text.index("Qolgan qismlari") < text.index("Tavsif")


def test_no_link_line_without_link():
    assert "Qolgan qismlari" not in caption(movie_description="Qisqa tavsif")


def test_short_description_stays_plain():
    text = caption(movie_description="x" * DESC_EXPAND_FROM)
    assert "<blockquote" not in text and "📝 <b>Tavsif:</b> " in text


def test_long_description_goes_into_expandable_quote_and_is_escaped():
    text = caption(movie_description="<b>Xavfli</b> & " + "a" * 300)
    assert "<blockquote expandable>" in text and text.count("</blockquote>") == 1
    quote = text[text.index("<blockquote expandable>"):text.index("</blockquote>")]
    assert "&lt;b&gt;Xavfli&lt;/b&gt; &amp; " in quote and "<b>" not in quote


def test_description_is_still_truncated_to_limit_inside_quote():
    text = caption(movie_description="a" * 900)
    quote = text[text.index("<blockquote expandable>") + 23:text.index("</blockquote>")]
    assert len(quote) == 403 and quote.endswith("...")
