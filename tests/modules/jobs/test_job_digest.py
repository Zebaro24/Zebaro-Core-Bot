import sys
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

if "app.core.config" not in sys.modules:
    sys.modules["app.core.config"] = MagicMock(settings=MagicMock())

from app.modules.jobs.report.market import demand as market_demand
from app.modules.jobs.report.market import market_insights, market_stats, salary_value
from app.modules.jobs.report.mine import my_insights, my_stats, search_label, week_results
from app.modules.jobs.select import cv
from app.modules.jobs.tg.formatters.stats import (
    format_digest_plain,
    format_market_plain,
    format_market_rich,
    format_week_rich,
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


def test_the_week_is_one_short_message_and_a_plain_fallback():
    digest = _digest()

    rich, plain = format_week_rich(digest), format_digest_plain(digest)

    assert "<h3>📅 Неделя 29.09 — 06.10</h3>" in rich
    assert "✅ Откликов <b>1</b>" in rich and "📨 Ответов за неделю нет" in rich
    assert "✋ Сделать" in rich and "✅ Делать ничего не нужно" in rich  # nothing fired
    assert "<pre>" not in rich and "Кого ищут компании" not in rich  # the charts are gone
    assert "Ничего не дали" not in rich  # the boards are the daily message's
    assert "<b>📅 Неделя 29.09 — 06.10</b>" in plain and "<details>" not in plain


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
    assert "📊 За 4 недели: 4 откликов → 👍 2 · 🗓 2 · 🎉 1 · ❌ 1" in format_week_rich(digest)
    assert "Ответили по площадкам · 4 недели: Dou 2/3 · Djinni 0/1" in format_week_rich(digest)


def test_no_outcome_yet_shows_no_section():
    applied = [_doc(user_status="applied", status_updated_at=NOW)]

    assert my_stats(applied, [], applied, [], NOW, [])["outcomes"] is None
    assert "За 4 недели" not in format_week_rich(_digest())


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


def test_a_fall_of_everything_found_is_still_the_market():
    prev = [_doc(moderation="sent", matched_stack=["Python"]) for _ in range(10)]
    now = [_doc(moderation="sent", matched_stack=["Python"]) for _ in range(5)]

    kinds = [item["kind"] for item in market_insights(market_stats(now, prev))]

    assert "volume" in kinds and "filter_change" not in kinds


# --- the week's results and what to do (03.12.2026) ------------------------------------------


def _applied(days_ago: float, **fields):
    return _doc(user_status="applied", status_updated_at=NOW - timedelta(days=days_ago), **fields)


def _week(docs):
    return week_results(docs, NOW - timedelta(days=7), NOW, NOW - timedelta(days=28), silence_days=21)


def test_an_answer_this_week_counts_also_for_an_older_application():
    docs = [
        _applied(2, outcome="reply", outcome_at=NOW - timedelta(days=1)),
        _applied(12, outcome="interview", outcome_at=NOW - timedelta(days=3)),  # applied two weeks ago
        _applied(20, outcome="rejected", outcome_at=NOW - timedelta(days=5)),
        _applied(30, outcome="rejected", outcome_at=NOW - timedelta(days=2), status_reason="no_response"),
        _applied(15, outcome="reply", outcome_at=NOW - timedelta(days=10)),  # an answer of last week
        _applied(6, outcome="offer", outcome_at=NOW - timedelta(days=1), history=[
            {"to": "applied", "occurred_at": NOW - timedelta(days=6)},
            {"to": "replied", "occurred_at": NOW - timedelta(days=5)},  # the first answer: a day after
            {"to": "offer", "occurred_at": NOW - timedelta(days=1)},
        ]),
    ]  # fmt: skip

    week = _week(docs)

    assert (week["answers"], week["positive"], week["interviews"], week["rejected"]) == (4, 3, 1, 1)
    assert week["offers"] == 1
    assert week["late"] == 2 and week["closed_silent"] == 1  # the silence is not an answer
    assert week["reply_days_median"] == 5.0  # 1, 1, 5, 9, 15 days: the bot's silence left out
    assert [item["title"] for item in week["interviewing"]] == [None]


def test_who_to_remind_is_a_week_to_the_silence_without_an_answer():
    docs = [
        _applied(3, company="Fresh"),
        _applied(8, company="Remind", link="https://x/1"),
        _applied(19, company="Oldest"),
        _applied(22, company="Silence closes it"),
        _applied(10, company="Answered", outcome="reply", outcome_at=NOW),
    ]

    follow = _week(docs)["follow_up"]

    assert follow["count"] == 2 and [item["company"] for item in follow["items"]] == ["Oldest", "Remind"]


def test_to_do_lines_show_only_what_fired():
    me = my_stats([], [], [], [], NOW, [])
    me["week"] = _week([_applied(9, company="<Acme>", link="https://x/?a=1&b=2"), _applied(4, outcome="interview",
                        outcome_at=NOW - timedelta(days=1), company="Beta")])  # fmt: skip
    me["pending"] = {"count": 4, "old": 4}
    me["dead_searches"] = ["Djinni · react"]
    me["filter_misses"] = {"mismatch": 3, "promised": 10, "reasons": {"experience": 2, "english": 1}}
    digest = {**_digest(), "me": me}

    text = format_week_rich(digest)

    assert "🗓 Идут интервью: Beta" in text
    assert (
        '📬 Без ответа больше недели — напомнить о себе: <b>1</b> · <a href="https://x/?a=1&amp;b=2">&lt;Acme&gt;</a>'
        in text
    )
    assert "⏳ 🔥 ждут решения дольше 3 дней: <b>4</b>" in text
    assert "🗑 Поиски без единого отклика за 4 недели — убрать: Djinni · react" in text
    assert "🔧 Фильтр прислал 🔥, куда ты не прошёл: 3 из 10, чаще всего — опыт" in text
    assert "Делать ничего не нужно" not in text
    assert "<a " not in format_digest_plain(digest)  # plain names, no links


def test_the_topics_to_learn_are_read_from_the_texts():
    rag = "Requirements:\nPython, RAG, pgvector and embeddings\nNice to have:\nKafka"
    found = [_doc(moderation="sent", description=rag, matched_stack=["Python"])] * 4
    found += [_doc(moderation="sent", description="Python, SQL, Git and n8n", matched_stack=["Python"])] * 6
    found += [_doc(moderation="sent", description="Python, Ansible", matched_stack=["Python"])] * 2
    found += [_doc(moderation="sent", description="Python", matched_stack=["Python"])] * 18

    market = market_stats(found, [])

    assert market["missing_skills"] == [
        {"name": "n8n", "count": 6, "plus": 0, "share": 0.2},
        {"name": "RAG", "count": 4, "plus": 0, "share": pytest.approx(4 / 30)},
        {"name": "Embeddings / vector search", "count": 4, "plus": 0, "share": pytest.approx(4 / 30)},  # one topic
        {"name": "Kafka", "count": 0, "plus": 4, "share": 0.0},  # only ever a plus, so last
    ]  # Ansible is under 10%; SQL and Git he has
    text = format_week_rich({**_digest(), "market": market})
    assert (
        "🧩 Доучить — просят, а в CV нет (из 30 подходящих, +N — «будет плюсом»): "
        "n8n <b>6</b> · RAG <b>4</b> · Embeddings / vector search <b>4</b> · Kafka <b>0</b> +4" in text
    )
    assert market_stats(found[:3], [])["missing_skills"] == []  # too few to say


@pytest.mark.parametrize(
    "text,topic",
    [
        ("Досвід з мікросервісною архітектурою", "Microservices"),
        ("Опыт с микросервисами", "Microservices"),
        ("fine-tuned models", "Fine-tuning"),
        ("a guardrail against prompt injections", "Guardrails / prompt injection"),
    ],
)
def test_a_topic_is_found_in_the_forms_vacancies_use(text, topic):
    market = market_stats([_doc(moderation="sent", description=f"Python. {text}")] * 5, [])

    assert [item["name"] for item in market["missing_skills"]] == [topic]


def test_a_topic_to_learn_is_in_no_cv_and_costs_no_tier():
    known = {word for words in cv.SKILLS.values() for word in words}

    assert not known & {word for words in cv.LEARN.values() for word in words}
    assert cv.fit(cv.AI, "AI Engineer", "Python, LLM, n8n, embeddings, OCR").gaps == []


# --- the market in counts (03.12.2026) -------------------------------------------------------


def _vacancy(title, description="", **fields):
    return _doc(title=title, description=description, **{"moderation": "rejected_by_filter", **fields})


def test_the_market_counts_who_is_looked_for_and_what_they_ask():
    found = [
        _vacancy("AI/ML Engineer", "Requirements:\nPython, LLM\nNice to have:\nKafka", required_years=3, english="B2",
                 work_format="remote", moderation="sent"),
        _vacancy("Full Stack Developer (Python/React)", "Python, TypeScript, React", required_years=2,
                 english="B1", work_format="remote"),
        _vacancy("Senior Java Developer", "Java, Kafka, AWS", required_years=6, english="C1", work_format="office"),
        _vacancy("Data Engineer", "Python, Spark", required_years=4),
        _vacancy("Office Manager", filter_reason="not a developer role"),  # not counted at all
    ]  # fmt: skip

    demand = market_demand(found, found[:2])

    assert (demand["total"], demand["total_prev"], demand["fit"]) == (4, 2, 1)
    assert demand["roles"] == {"AI / LLM": 1, "Fullstack": 1, "Backend": 1, "Data / ML": 1}
    assert demand["years"] == {"≤1": 0, "2": 1, "3": 1, "4": 1, "5+": 1, "?": 0}
    assert demand["english"] == {"≤B1": 1, "B2": 1, "C1+": 1, "?": 1}
    tech = {item["name"]: (item["count"], item["in_cv"]) for item in demand["tech"]}
    assert tech["Python"] == (3, True) and tech["TypeScript"] == (1, True)
    assert tech["Kafka"] == (1, False)  # the Java vacancy needs it; the AI one only as a plus
    assert tech["AWS"] == (1, False) and tech["Spark"] == (1, False)


def test_the_market_message_is_tables_of_counts():
    found = [_vacancy("Python Developer", "Python, Docker, AWS", required_years=3, english="B1")] * 3
    found += [_vacancy("Fullstack <Dev>", "Python, React", required_years=5, english="B2", moderation="sent")]
    digest = {**_digest(), "market": {**market_stats(found, []), "demand": market_demand(found, [])}}

    rich, plain = format_market_rich(digest), format_market_plain(digest)

    assert rich is not None and plain is not None
    assert "<h3>🌍 Рынок · 29.09 — 06.10</h3>" in rich
    assert "Вакансий разработчиков по твоим поискам: <b>4</b> (неделей раньше 0) · подходят тебе <b>1</b> (25%)" in rich
    assert '<tr><td>Backend</td><td align="right"><b>3</b></td><td align="right">75%</td></tr>' in rich
    assert "<th>3</th><th>5+</th>" in rich  # empty buckets are left out
    assert "2 · ты" not in rich  # no vacancy asked for 2: the bucket is left out with its mark
    assert (
        '<tr><td>AWS</td><td align="right"><b>3</b></td><td align="right">75%</td><td align="center">❌</td></tr>'
        in rich
    )
    assert "🧰 Требуют: Python 4 · Docker 3 · AWS 3 ❌" in plain
    assert format_market_rich({**_digest(), "market": {"demand": market_demand([])}}) is None


@pytest.mark.asyncio
async def test_the_digest_goes_out_as_two_messages(mocker):
    from app.modules.jobs.tg.notifications import digest as sender

    found = [_vacancy("Python Developer", "Python", moderation="sent")]
    payload = {**_digest(), "market": {**market_stats(found, []), "demand": market_demand(found, [])}}
    mocker.patch.object(sender, "get_digest", AsyncMock(return_value=payload))
    bot = MagicMock(send_rich_message=AsyncMock(), send_message=AsyncMock())

    await sender.send_stats_digest(bot, 1)

    sent = [call.kwargs["rich_message"].html for call in bot.send_rich_message.await_args_list]
    assert len(sent) == 2 and "📅 Неделя" in sent[0] and "🌍 Рынок" in sent[1]


@pytest.mark.parametrize(
    "title,role",
    [
        ("Python Developer", "Backend"),
        ("Python Developer (Full-time)", "Backend"),
        ("Go Developer", "Backend"),
        ("Node.js Developer", "Backend"),
        ("Kotlin Backend Developer", "Backend"),
        ("Python/React Developer", "Fullstack"),
        ("Node.js / React Developer", "Fullstack"),
        ("Full Stack Engineer", "Fullstack"),
        ("AI/ML Engineer", "AI / LLM"),
        ("ML Engineer", "Data / ML"),
        ("Data Engineer", "Data / ML"),
        ("DevOps Engineer", "DevOps / Cloud"),
        ("iOS Developer", "Mobile"),
        ("React Native Developer", "Mobile"),
        ("JavaScript Developer", "Frontend"),
        ("Software Engineer", "Другое"),
    ],
)
def test_the_role_by_the_title(title, role):
    from app.modules.jobs.report.market import _role

    assert _role(title) == role
