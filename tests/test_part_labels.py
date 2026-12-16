from types import SimpleNamespace

from utils.movie_card import movie_button_text, part_prefix


def movie(**kw):
    base = dict(movie_name="Saraning San’ati", movie_year=2023, parent_movie_id=None, part_number=None,
                rating_count=0, average_rating=0.0)
    base.update(kw)
    return SimpleNamespace(**base)


def test_part_gets_number_prefix_so_identical_names_are_distinguishable():
    texts = [movie_button_text(movie(parent_movie_id=195, part_number=n)) for n in (1, 7, 8)]
    assert texts == [
        "🎬 1-qism · Saraning San’ati (2023)",
        "🎬 7-qism · Saraning San’ati (2023)",
        "🎬 8-qism · Saraning San’ati (2023)",
    ]


def test_root_movie_has_no_part_prefix():
    assert part_prefix(movie()) == ""
    assert movie_button_text(movie()) == "🎬 Saraning San’ati (2023)"


def test_part_number_is_first_so_telegram_truncation_cannot_hide_it():
    long_name = "Wall Street: Money Never Sleeps (Uoll-strit: Pul hech qachon uxlamaydi)"
    text = movie_button_text(movie(movie_name=long_name, parent_movie_id=206, part_number=2))
    assert text.startswith("🎬 2-qism · ")


def test_rating_and_unknown_year_and_missing_part_number():
    text = movie_button_text(movie(movie_year=None, rating_count=3, average_rating=4.5, parent_movie_id=1, part_number=3))
    assert text == "🎬 3-qism · Saraning San’ati (?) ⭐ 4.5"
    # parent bor, lekin qism raqami kiritilmagan — "None-qism" chiqmasligi kerak
    assert part_prefix(movie(parent_movie_id=1, part_number=None)) == ""
