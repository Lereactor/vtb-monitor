"""DownRadar: crowd complaints compared with the site's own hourly baseline."""
import re

import requests
from bs4 import BeautifulSoup

from .base import ERROR, OK, OUTAGE, FetchError, SourceResult, fetch

NAME = "downradar"
PAGE = "vtb.ru"
# «За последний час - N» until 17.10.2026, «Жалоб за час - N» since
HOUR_RE = re.compile(r"(?:За последний час|Жалоб за час)\s*-\s*(\d+)", re.I)
# "есть проблемы" means "more than usual for this hour": on a quiet page (broker.vtb.ru had
# no complaints in 30 days) one complaint is enough, and on vtb.ru it lingers at 4-9 an hour
MIN_HOUR_COMPLAINTS = 10
# db.vtb.ru (Бизнес-онлайн) gets 0-6 complaints a day (20 in 30 days to 15.10): a few in one hour
# is already unusual there
MIN_HOUR_COMPLAINTS_BY_PAGE = {"db.vtb.ru": 3}


def _url(page):
    return f"https://downradar.ru/ne-rabotaet/{page}"


def _find_status(soup, page):
    """Status text from this domain's alert block; other alert blocks are ignored."""
    status_re = re.compile(r"Статус\s+" + re.escape(page) + r"\s*:\s*(.+)", re.I | re.S)
    for alert in soup.select("div.alert"):
        for string in alert.find_all(string=True):
            match = status_re.search(string)
            if match:
                return " ".join(match.group(1).split()).lower().rstrip(".")
    return None


NEW_HOUR_RE = re.compile(r"Жалоб\s*-\s*(?:мало|много)\s+час:\s*(\d+)", re.I)


def _parse_new_layout(soup, page, url):
    text = " ".join(soup.get_text(" ", strip=True).split())
    if page == "broker.vtb.ru":
        status_re = re.compile(r"Жалобы на\s+ВТБ Брокер\s+(в пределах обычного|выше обычного|не в пределах обычного)", re.I)
    else:
        status_re = re.compile(
            r"Жалобы на\s+.*?" + re.escape(page) + r"\)?\s+(в пределах обычного|выше обычного|не в пределах обычного)", re.I
        )
    match = status_re.search(text)
    if not match:
        return SourceResult(NAME, ERROR, "не найден статус на странице", url)
    status = match.group(1).lower()
    hour = NEW_HOUR_RE.search(text)
    if hour is None:
        if status == "в пределах обычного":
            return SourceResult(NAME, OK, status, url)
        return SourceResult(NAME, ERROR, f"{status}, но не найдено число жалоб за час (страница изменилась?)", url)
    details = f"{status}, жалоб за час: {hour.group(1)}"
    if status == "в пределах обычного":
        return SourceResult(NAME, OK, details, url)
    if int(hour.group(1)) < MIN_HOUR_COMPLAINTS_BY_PAGE.get(page, MIN_HOUR_COMPLAINTS):
        return SourceResult(NAME, OK, details + " (мало для тревоги)", url)
    return SourceResult(NAME, OUTAGE, details, url)


def parse(html, page=PAGE):
    url = _url(page)
    soup = BeautifulSoup(html, "html.parser")
    status = _find_status(soup, page)
    if status is None:
        return _parse_new_layout(soup, page, url)
    hour = HOUR_RE.search(soup.get_text(" "))
    if hour is None:
        # the thresholds need the count: without it every "есть проблемы" would be an alert
        # (that happened for 5 days when the page changed); report it as the site being broken
        return SourceResult(NAME, ERROR, f"{status}, но не найдено число жалоб за час (страница изменилась?)", url)
    details = f"{status}, жалоб за час: {hour.group(1)}"
    if status == "нет проблем":
        return SourceResult(NAME, OK, details, url)
    if "есть проблем" in status:
        if int(hour.group(1)) < MIN_HOUR_COMPLAINTS_BY_PAGE.get(page, MIN_HOUR_COMPLAINTS):
            return SourceResult(NAME, OK, details + " (мало для тревоги)", url)
        return SourceResult(NAME, OUTAGE, details, url)
    return SourceResult(NAME, ERROR, f"неизвестный статус: {status}", url)


def check(session=requests, page=PAGE):
    try:
        resp = fetch(_url(page), session=session)
    except FetchError as exc:
        return SourceResult(NAME, ERROR, str(exc), _url(page))
    return parse(resp.content, page)
