import re
from pathlib import Path

from monitor.sources import base, downradar
from monitor.sources.base import ERROR, OK, OUTAGE
from tests.fakes import FakeResp, FakeSession

OK_HTML = (Path(__file__).parent / "fixtures" / "downradar_ok.html").read_text(encoding="utf-8")


def with_hour(html, count):
    return re.sub(r'((?:За последний час|Жалоб за час) - <b[^>]*>)\d+', rf'\g<1>{count}', html)



def test_ok_page():
    result = downradar.parse(OK_HTML)
    assert result.status == OK
    assert re.search(r"нет проблем, жалоб за час: \d+", result.details)


def test_problems_is_outage():
    html = with_hour(OK_HTML.replace("Статус Vtb.ru : нет проблем", "Статус Vtb.ru : есть проблемы"), 87)
    result = downradar.parse(html)
    assert result.status == OUTAGE
    assert result.details == "есть проблемы, жалоб за час: 87"


def test_problems_with_few_complaints_is_ok():
    html = with_hour(OK_HTML.replace("Статус Vtb.ru : нет проблем", "Статус Vtb.ru : есть проблемы"), 9)
    result = downradar.parse(html)
    assert result.status == OK
    assert result.details == "есть проблемы, жалоб за час: 9 (мало для тревоги)"


def test_problems_at_threshold_is_outage():
    html = with_hour(OK_HTML.replace("Статус Vtb.ru : нет проблем", "Статус Vtb.ru : есть проблемы"), 10)
    assert downradar.parse(html).status == OUTAGE


def test_missing_status_is_error():
    assert downradar.parse("<html><body>пусто</body></html>").status == ERROR


def test_unknown_status_is_error():
    html = OK_HTML.replace("Статус Vtb.ru : нет проблем", "Статус Vtb.ru : загадка")
    assert downradar.parse(html).status == ERROR


def test_crlf_and_nbsp_variants_are_ok():
    crlf = OK_HTML.replace("\n", "\r\n")
    nbsp = OK_HTML.replace("Статус Vtb.ru : нет проблем", "Статус\xa0Vtb.ru\xa0:\xa0нет\xa0проблем")
    assert downradar.parse(crlf).status == OK
    assert downradar.parse(nbsp).status == OK


def test_capitalised_status_with_dot_is_ok():
    html = OK_HTML.replace("Статус Vtb.ru : нет проблем", "Статус Vtb.ru : Нет проблем.")
    assert downradar.parse(html).status == OK


def test_ignores_other_domain_alert():
    decoy = '<div class="alert">Статус Sberbank.ru : нет проблем</div>'
    html = (with_hour(OK_HTML, 50)
            .replace("Статус Vtb.ru : нет проблем", "Статус Vtb.ru : есть проблемы")
            .replace('<div class="alert alert-success"', decoy + '<div class="alert alert-success"', 1))
    assert html.index("Sberbank.ru") < html.index("Статус Vtb.ru")
    assert downradar.parse(html).status == OUTAGE


def test_check_reports_fetch_error(monkeypatch):
    monkeypatch.setattr(base, "sleep", lambda seconds: None)
    result = downradar.check(FakeSession(FakeResp(500), FakeResp(502)))
    assert result.status == ERROR


BROKER_HTML = (Path(__file__).parent / "fixtures" / "downradar_broker_ok.html").read_text(encoding="utf-8")


def test_broker_page():
    result = downradar.parse(BROKER_HTML, "broker.vtb.ru")
    assert result.status == OK
    assert result.url == "https://downradar.ru/ne-rabotaet/broker.vtb.ru"


def test_broker_problems_is_outage():
    html = BROKER_HTML.replace("Статус Broker.vtb.ru : нет проблем", "Статус Broker.vtb.ru : есть проблемы")
    # a single complaint on a quiet page already flips the site's status
    assert downradar.parse(with_hour(html, 1), "broker.vtb.ru").status == OK
    assert downradar.parse(with_hour(html, 12), "broker.vtb.ru").status == OUTAGE


def test_vtb_status_does_not_match_broker_page():
    # "Статус Broker.vtb.ru" must not be read as the vtb.ru status
    assert downradar.parse(BROKER_HTML, "vtb.ru").status == ERROR


def test_check_fetches_given_page():
    session = FakeSession(FakeResp(200, BROKER_HTML))
    downradar.check(session, "broker.vtb.ru")
    assert session.calls[0][1] == "https://downradar.ru/ne-rabotaet/broker.vtb.ru"


def test_business_page_alerts_on_fewer_complaints():
    # db.vtb.ru gets a few complaints a day: 3 in an hour is already unusual there
    html = BROKER_HTML.replace("Broker.vtb.ru", "Db.vtb.ru").replace("broker.vtb.ru", "db.vtb.ru")
    html = html.replace("Статус Db.vtb.ru : нет проблем", "Статус Db.vtb.ru : есть проблемы")
    assert downradar.parse(with_hour(html, 2), "db.vtb.ru").status == OK
    assert downradar.parse(with_hour(html, 3), "db.vtb.ru").status == OUTAGE


# since 17.10.2026 the page says «Жалоб за час - N» instead of «За последний час - N»
DB_HTML = (Path(__file__).parent / "fixtures" / "downradar_db_ok.html").read_text(encoding="utf-8")


def test_new_layout_hour_count():
    result = downradar.parse(DB_HTML, "db.vtb.ru")
    assert result.status == OK
    assert result.details == "нет проблем, жалоб за час: 0"
    html = DB_HTML.replace("Статус Db.vtb.ru : нет проблем", "Статус Db.vtb.ru : есть проблемы")
    assert downradar.parse(with_hour(html, 2), "db.vtb.ru").status == OK
    assert downradar.parse(with_hour(html, 3), "db.vtb.ru").status == OUTAGE


def test_missing_hour_count_is_error():
    # without the count the threshold cannot work: report the page change instead of alerting
    html = re.sub(r"Жалоб за час - <b[^>]*>\d+</b>", "", DB_HTML)
    for page_html in (html, html.replace("Статус Db.vtb.ru : нет проблем", "Статус Db.vtb.ru : есть проблемы")):
        result = downradar.parse(page_html, "db.vtb.ru")
        assert result.status == ERROR
        assert "не найдено число жалоб" in result.details


DB_2026_HTML = (Path(__file__).parent / "fixtures" / "downradar_2026_layout.html").read_text(encoding="utf-8")


def test_2026_layout_is_ok():
    result = downradar.parse(DB_2026_HTML, "db.vtb.ru")
    assert result.status == OK
    assert result.details == "в пределах обычного, жалоб за час: 0"


def test_2026_layout_problem_uses_threshold():
    html = DB_2026_HTML.replace("в пределах обычного", "выше обычного")
    html = re.sub(r"Жалоб - (?:мало|много)", "Жалоб - много", html)
    html = re.sub(r"час: <b>\d+</b>", "час: <b>3</b>", html)
    result = downradar.parse(html, "db.vtb.ru")
    assert result.status == OUTAGE
    assert result.details == "выше обычного, жалоб за час: 3"


BROKER_2026_HTML = (Path(__file__).parent / "fixtures" / "downradar_broker_2026_layout.html").read_text(encoding="utf-8")


def test_broker_2026_layout_is_ok():
    result = downradar.parse(BROKER_2026_HTML, "broker.vtb.ru")
    assert result.status == OK
    assert result.details == "в пределах обычного, жалоб за час: 0"
