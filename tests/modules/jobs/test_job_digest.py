import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

if "app.core.config" not in sys.modules:
    sys.modules["app.core.config"] = MagicMock(settings=MagicMock())

from app.modules.jobs.report.market import market_insights, market_stats, salary_value
from app.modules.jobs.report.mine import my_insights, my_stats, search_label
from app.modules.jobs.tg.formatters.stats import (
    format_digest_plain,
    format_market_rich,
    format_me_rich,
)

NOW = datetime(2026, 10, 6, 12)


def _doc(**fields):
    base = {"platform_name": "Dou", "moderation": "review", "user_status": "pending", "found_at": NOW}
    return {**base, **fields}


def test_market_counts_only_his_field_and_reads_the_asks():
    found = [
        _doc(required_years=2, english="B1", matched_stack=["Python"], salary="$2000–3000"),
        _doc(required_years=3, english="B2", matched_stack=["Python", "React"], matched_bonus=["Docker"]),
        _doc(moderation="rejected_by_filter", filter_reason="experience", required_years=5, english="C1"),
        _doc(moderation="rejected_by_filter", filter_reason="other stack"),  # not his field
    ]
    found_prev = [_doc(matched_stack=["React"])] * 2

    market = market_stats(found, found_prev)

    assert market["in_field"] == 3 and market["surfaced"] == 2 and market["in_field_prev"] == 2
    assert market["years"] == {"≤1": 0, "2": 1, "3": 1, "4+": 1, "?": 0}
    assert market["english"] == {"≤B1": 1, "B2": 1, "C1+": 1, "?": 0}
    python = market["top_tech"][0]
    assert python == {"name": "Python", "share": 1.0, "delta": 1.0}  # absent last week: came from nothing
    react = next(tech for tech in market["top_tech"] if tech["name"] == "React")
    assert react["delta"] == pytest.approx(-0.5)
    assert market["blockers"] == {"experience": 1}
    assert market["salary"] is None  # one salary is not a median


def test_market_insights_name_the_wall_and_the_trends():
    found = [_doc(moderation="rejected_by_filter", filter_reason="senior")] * 6 + [
        _doc(english="B2", matched_stack=["Python"]),
        _doc(english="B1", matched_stack=["Python"]),
    ] * 3
    market = market_stats(found, [_doc(matched_stack=["React"])] * 20)

    kinds = [item["kind"] for item in market_insights(market)]

    assert kinds[0] == "seniority_wall"
    assert "english_gate" in kinds and "tech_rising" in kinds and "volume" in kinds


def test_my_week_counts_the_funnel_answers_reasons_and_filter_misses():
    answered = NOW - timedelta(hours=5)
    this_week = [
        _doc(user_status="applied", status_updated_at=answered, moderation="top", click_count=2),
        _doc(user_status="mismatch", status_reason="experience", required_years=4, status_updated_at=answered,
             moderation="sent"),
        _doc(user_status="blocked", platform_name="Djinni", status_updated_at=answered),
        _doc(user_status="not_interested", status_reason="role", status_updated_at=answered),
    ]  # fmt: skip
    last_week = [_doc(user_status="applied", status_updated_at=NOW - timedelta(days=8))] * 3
    pending = [_doc(found_at=NOW - timedelta(days=5)), _doc()]
    found = [*this_week, _doc(moderation="rejected_by_filter")]

    me = my_stats(this_week, last_week, this_week, pending, NOW, found)

    assert me["decisions"] == {"applied": 1, "mismatch": 1, "not_interested": 1, "blocked": 1}
    assert me["funnel"] == {"found": 5, "surfaced": 4, "opened": 1, "applied": 1}
    assert me["prev"]["applied"] == 3
    assert me["apply_rate"] == 0.25
    assert me["mismatch_reasons"] == {"experience": 1, "site": 1}
    assert me["not_interested_reasons"] == {"role": 1}
    assert me["filter_misses"]["mismatch"] == 1 and me["filter_misses"]["promised"] == 2
    assert me["pending"] == {"count": 2, "old": 1}
    assert me["searches"] is None  # no search has enough answers yet


def test_my_insights_compare_sites_and_tiers():
    dou = [_doc(user_status="applied", moderation="top", status_updated_at=NOW)] * 6
    djinni = [_doc(user_status="blocked", platform_name="Djinni", moderation="review", status_updated_at=NOW)] * 6
    me = my_stats(dou + djinni, [], dou + djinni, [], NOW, [])

    kinds = {item["kind"]: item for item in my_insights(me, market_stats([]))}

    assert kinds["platform_gap"]["best"] == "Dou" and kinds["platform_gap"]["worst_blocked"] == 6
    assert kinds["tiers"]["top"] == 1.0 and kinds["tiers"]["review"] == 0.0
    assert kinds["main_gap"]["reason"] == "site"


@pytest.mark.parametrize(
    "text,value",
    [("$3500–4500", 4000), ("до $2500", 2500), ("від $3 000", 3000), ("20 000 грн", None), (None, None)],
)
def test_salary_value(text, value):
    assert salary_value(text) == value


@pytest.mark.parametrize(
    "url,label",
    [
        ("https://jobs.dou.ua/vacancies/?remote&category=Python", "DOU · Python remote"),
        ("https://djinni.co/jobs/keyword-python/?employment=remote&exp_level=1y", "Djinni · python"),
        ("https://djinni.co/jobs/?all_keywords=FastAPI&employment=remote", "Djinni · FastAPI"),
        ("https://djinni.co/jobs/?all_keywords=python&employment=remote&page=2", "Djinni · python p2"),
        (
            "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=data%20engineer&f_WT=2",
            "LinkedIn · data engineer",
        ),
        (
            "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
            "?keywords=%22python%20developer%22%20OR%20%22python%20engineer%22&f_WT=2",
            "LinkedIn · python developer OR python engineer",
        ),
        ("https://www.work.ua/jobs-remote-python+developer/", "Work.ua · remote python developer"),
        (None, "?"),
    ],
)
def test_search_label(url, label):
    assert search_label(url) == label


def _digest():
    found = [
        _doc(required_years=2, english="B2", matched_stack=["Python"], moderation="top"),
        _doc(moderation="rejected_by_filter", filter_reason="senior"),
    ]
    answered = [_doc(user_status="applied", status_updated_at=NOW, platform_name="<b>Dou</b>")]
    market = market_stats(found, [])
    me = my_stats(answered, [], answered, [], NOW, found)
    return {
        "period_days": 7,
        "since": NOW - timedelta(days=7),
        "until": NOW,
        "market": market,
        "me": me,
        "market_insights": market_insights(market),
        "my_insights": my_insights(me, market),
        "silent_sources": ["Work.ua"],
    }


def test_the_digest_renders_in_two_messages_and_a_plain_fallback():
    digest = _digest()

    market, me, plain = format_market_rich(digest), format_me_rich(digest), format_digest_plain(digest)

    assert "Кого ищут компании" in market and "29.09 — 06.10.2026" in market
    assert "<pre>" in market and "Что отсекает тебя" in market and "💡 Выводы" in market
    assert "Твои отклики" in me and "Воронка недели" in me
    assert "Ничего не дали за период: <b>Work.ua</b>" in me
    assert "<b>Dou</b>" not in me and "&lt;b&gt;Dou&lt;/b&gt;" in me  # names are escaped
    assert "Вакансии за 7 дней" in plain


def test_the_owner_is_marked_on_the_charts():
    market = format_market_rich(_digest())

    assert "до B1" in market and "← ты" in market


def test_a_search_never_lands_on_both_lists_or_under_a_thumbs_up_at_zero():
    good = [_doc(user_status="applied", search_url="https://djinni.co/jobs/keyword-python/")] * 8
    dead = [_doc(user_status="not_interested", search_url="https://djinni.co/jobs/keyword-react/")] * 8

    searches = my_stats([], [], good + dead, [], NOW, [])["searches"]

    assert [s["label"] for s in searches["best"]] == ["Djinni · python"]
    assert [s["label"] for s in searches["worst"]] == ["Djinni · react"]


def test_a_search_no_longer_searched_is_not_compared():
    kept, gone = "https://djinni.co/jobs/keyword-python/", "https://djinni.co/jobs/?primary_keyword=Data+Engineer"
    window = [_doc(user_status="applied", search_url=kept)] * 8 + [
        _doc(user_status="not_interested", search_url=gone)
    ] * 8
    window += [_doc(user_status="not_interested", search_url=kept)] * 8

    me = my_stats([], [], window, [], NOW, [], current_searches={kept})

    assert me["dead_searches"] == [] and me["searches"] is None  # one search left: nothing to compare


def test_what_came_of_the_applications_counts_each_step_with_the_ones_past_it():
    applied = [
        _doc(user_status="applied", status_updated_at=NOW, outcome="offer"),
        _doc(user_status="applied", status_updated_at=NOW, outcome="interview"),
        _doc(user_status="applied", status_updated_at=NOW, outcome="rejected", platform_name="Djinni"),
        _doc(user_status="applied", status_updated_at=NOW),
    ]

    outcomes = my_stats(applied, [], applied, [], NOW, [])["outcomes"]

    assert {key: outcomes[key] for key in ("applied", "replied", "interview", "offer", "rejected")} == {
        "applied": 4, "replied": 2, "interview": 2, "offer": 1, "rejected": 1,
    }  # fmt: skip
    assert outcomes["by_platform"][0] == {"platform": "Dou", "applied": 3, "replied": 2, "interview": 2,
                                          "offer": 1, "rejected": 0}  # fmt: skip
    digest = {**_digest(), "me": my_stats(applied, [], applied, [], NOW, [])}
    assert "После отклика" in format_me_rich(digest)


def test_no_outcome_yet_shows_no_section():
    applied = [_doc(user_status="applied", status_updated_at=NOW)]

    assert my_stats(applied, [], applied, [], NOW, [])["outcomes"] is None
    assert "После отклика" not in format_me_rich(_digest())


@pytest.mark.asyncio
async def test_partial_matches_do_not_wait_for_an_answer(sql_db):
    """👀 are a side list: left alone, they are not counted as waiting (16.11.2026)."""
    from app.modules.jobs import store
    from app.modules.jobs.report import digest

    found = datetime.utcnow() - timedelta(days=1)
    await store.put([
        {"title": tier, "moderation": tier, "user_status": status, "found_at": found}
        for tier, status in (("top", "pending"), ("sent", "pending"), ("review", "pending"), ("sent", "applied"))
    ])  # fmt: skip

    me = (await digest.get_digest(7))["me"]

    assert me["pending"]["count"] == 2  # top and sent; the 👀 and the answered one are not waiting


def test_a_field_shrunk_by_a_new_filter_is_not_read_as_the_market():
    # 26.11.2026: "off track" came in W47 and the review saw the field fall by half.
    prev = [_doc(moderation="sent", matched_stack=["Python"]) for _ in range(10)]
    now = [_doc(moderation="sent", matched_stack=["Python"]) for _ in range(5)]
    now += [_doc(moderation="rejected_by_filter", filter_reason="off track") for _ in range(5)]

    market = market_stats(now, prev)
    insights = market_insights(market)

    assert (market["found_total"], market["found_total_prev"]) == (10, 10)
    assert market["new_filters"] == {"off track": 5}
    change = next(item for item in insights if item["kind"] == "filter_change")
    assert "volume" not in [item["kind"] for item in insights]
    assert round(change["change"], 2) == -0.5 and change["total_change"] == 0

    text = format_market_rich({**_digest(), "market": market, "market_insights": insights})
    assert "это новый фильтр бота (data / ML / DevOps — не под резюме 5), а не рынок" in text


def test_a_fall_of_everything_found_is_still_the_market():
    prev = [_doc(moderation="sent", matched_stack=["Python"]) for _ in range(10)]
    now = [_doc(moderation="sent", matched_stack=["Python"]) for _ in range(5)]

    kinds = [item["kind"] for item in market_insights(market_stats(now, prev))]

    assert "volume" in kinds and "filter_change" not in kinds


def test_boards_left_for_the_home_pc_are_not_called_broken():
    digest = {**_digest(), "silent_sources": [], "sources": {"not_searched": ["Work.ua"], "broken": []}}

    me = format_me_rich(digest)

    assert "Ничего не дали" not in me and "🏠 Не искались — ПК был выключен: Work.ua" in me
