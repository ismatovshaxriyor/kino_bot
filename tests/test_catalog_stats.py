"""Bepul guruh sahifasidagi katalog statistikasi matni."""
from datetime import datetime

from services.catalog_stats import format_catalog

STATS = dict(movies=476, series=62, parts=1214, views=82653, fresh=0, top_viewed=[], longest=[], at=datetime(2026, 12, 27, 18, 5))


def test_numbers_names_and_escaping():
    text = format_catalog("A <b>", 1500, {**STATS, "fresh": 3, "longest": [{"name": "Tom & Jerri (Tom and Jerry)", "total": 12}]})
    assert "A &lt;b&gt;" in text and "1 500" in text and "82 653" in text and "(1 214 qism)" in text
    assert "1. Tom &amp; Jerri · <b>12</b> qism" in text and "27.12.2026, 18:05" in text


def test_empty_sections_are_hidden():
    text = format_catalog("Guruh", None, STATS)
    assert not any(s in text for s in ("A'zolar", "qo'shildi", "Eng ko'p", "Eng uzun"))
