"""Narrow Chinese/English publication fields with exact original source spans.

An English calendar date or an unzoned clock is not a Beijing daily point.
Only explicit numeric offsets, UTC, GMT or Z establish an instant.  These
helpers do not rewrite the source display or certify the article's meaning.
Chinese source fields retain their existing Asia/Shanghai/day-only contract.
"""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import re

CN = timezone(timedelta(hours=8))
_MONTHS = {name.lower(): number for number, names in enumerate((
    ("Jan", "January"), ("Feb", "February"), ("Mar", "March"),
    ("Apr", "April"), ("May",), ("Jun", "June"), ("Jul", "July"),
    ("Aug", "August"), ("Sep", "Sept", "September"),
    ("Oct", "October"), ("Nov", "November"), ("Dec", "December")), 1)
    for name in names}
_MONTH = "(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_ORDINAL = r"(?:st|nd|rd|th)?"
_DATE = (r"(?:\d{4}-\d{2}-\d{2}|" + _MONTH + r"[ \t]+\d{1,2}" + _ORDINAL
         + r",?[ \t]+\d{4}|\d{1,2}" + _ORDINAL + r"[ \t]+" + _MONTH + r"[ \t]+\d{4})")
_ZONE = r"(?:Z|(?:UTC|GMT)(?:[+-]\d{2}:?\d{2})?|[+-]\d{2}:?\d{2})"
_TIME = (r"(?:(?:[T \t]+|[ \t]+at[ \t]+)(?P<hour>\d{1,2}):(?P<minute>\d{2})"
         r"(?::(?P<second>\d{2}))?(?:[ \t]*(?P<meridiem>AM|PM))?"
         r"(?:[ \t]*(?P<zone>" + _ZONE + r"))?)?")
_DISPLAY = re.compile(r"(?P<calendar>" + _DATE + r")" + _TIME, re.I)
_FIELD = re.compile(
    r"(?:^|[\n|>])[ \t>*#]*(?:First[ \t]+published(?:[ \t]+on)?|Date[ \t]+published|"
    r"Publication[ \t]+date|Published(?:[ \t]+on)?)"
    r"[ \t]*[*_]*[ \t]*[:：|]?[ \t]*[*_]*[ \t]*(?:\n[ \t]*)?"
    r"(?P<display>" + _DATE + _TIME + r")(?![A-Za-z0-9:+-]|\.\d)", re.I)


def markdown_date_view(source):
    """Decode only Markdown escapes of date separators, retaining raw spans.

    The output indices are Unicode code points. Each decoded character maps to
    the whole original spelling (including its escape), so no caller rewrites
    a saved source page or mistakenly publishes decoded offsets as raw offsets.
    """
    if not isinstance(source, str):
        raise ValueError("日期视图需要原始文本")
    view, spans, index = [], [], 0
    while index < len(source):
        start = index
        if source[index] == "\\" and index + 1 < len(source) and source[index + 1] in "-/:":
            index += 1
        view.append(source[index])
        index += 1
        spans.append((start, index))
    return "".join(view), spans


def parse_chinese_publication_display(display):
    """Parse a source display; keep day precision without a made-up midnight."""
    if not isinstance(display, str) or not 1 <= len(display) <= 80:
        raise ValueError("页面发布日期需要有界原始文字")
    parsed, _ = markdown_date_view(display)
    match = re.fullmatch(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})(?:日)?(?:[\sT]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", parsed.strip())
    if not match:
        raise ValueError("页面发布日期格式不在明确支持的格式内")
    try:
        year, month, dom = map(int, match.group(1, 2, 3))
        calendar = date(year, month, dom).isoformat()
        if match.group(4) is None:
            return None, calendar, "day"
        stamp = datetime(year, month, dom, int(match.group(4)), int(match.group(5)), int(match.group(6) or 0), tzinfo=CN)
        return stamp.isoformat(), calendar, "second" if match.group(6) is not None else "minute"
    except ValueError:
        raise ValueError("页面发布日期或时分秒不合法") from None


def chinese_publication_options(content, target_day):
    """Find explicit Chinese publication fields using original source evidence.

    A narrow government-portal masthead may precede the adjacent field label.
    Ordinary prose, standalone dates, edit/effective/event dates remain pending.
    """
    if not isinstance(content, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(target_day)):
        raise ValueError("日期选项需要原始文本与完整日期")
    date.fromisoformat(target_day)
    view, spans = markdown_date_view(content[:6000])
    expression = r"\d{4}(?:[-/]\d{1,2}[-/]\d{1,2}|年\d{1,2}月\d{1,2}日)(?:[ \t\r\n]+\d{1,2}:\d{2}(?::\d{2})?)?"
    rows = []
    for match in re.finditer(expression, view):
        start, end = spans[match.start()][0], spans[match.end() - 1][1]
        display = content[start:end]
        try:
            stamp, found_day, precision = parse_chinese_publication_display(display)
        except ValueError:
            continue
        before = view[max(0, match.start() - 60):match.start()]
        line_start = view.rfind("\n", 0, match.start()) + 1
        line_end = view.find("\n", match.end())
        line = view[line_start:line_end if line_end >= 0 else len(view)]
        excluded = bool(re.search(r"更新|编辑|修订|签发|成文|截至|预计|计划|活动|会议|投产|截止|施行|生效|将于|实施", before[-25:]))
        portal = r"(?:[\u4e00-\u9fffA-Za-z0-9·（）()]{1,40}(?:政务网|政府网)[ \t]+)?"
        heading = r"(?:(?:\\?#){1,6}[ \t]+)?"
        explicit = bool(re.search(r"(?:^|[\n|>])\s*" + heading + portal + r"(?:发布时间|发布日期|发布于|发表时间|发表日期|公告日期|刊发时间|时间)\s*[：:|*]*\s*$", before))
        standalone = start < 2000 and bool(re.fullmatch(r"\s*(?:[-|>*# ]*)" + re.escape(match.group()) + r"\s*(?:[| ]*(?:来源[：:].*)?)?", line))
        identity = json.dumps([start, end, display], ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        rows.append({"option_id": "pub-" + sha256(identity.encode("utf8")).hexdigest()[:16],
            "publication": {"kind": "published", "display": display, "start": start, "end": end, "timezone": "Asia/Shanghai"},
            "published_at": stamp, "published_date": found_day, "publication_precision": precision,
            "eligible": found_day == target_day and not excluded and explicit,
            "basis": "explicit_publication_label_machine_check" if explicit else "standalone_header_date_machine_check" if standalone else "unverified_calendar_reference",
            "context": content[max(0, start - 60):min(len(content), end + 80)]})
        if len(rows) >= 16:
            break
    valid_dates = {(row["published_at"], row["published_date"], row["publication_precision"]) for row in rows if row["eligible"]}
    if len(valid_dates) > 1:
        for row in rows:
            row.update(eligible=False, conflict=True)
    return rows


def _calendar(value):
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value)
    cleaned = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", value, flags=re.I)
    parts = cleaned.replace(",", "").replace(".", "").split()
    if len(parts) != 3:
        raise ValueError("Unsupported English publication calendar")
    if parts[0].isdigit():
        dom, month, year = parts
    else:
        month, dom, year = parts
    return date(int(year), _MONTHS[month.lower()], int(dom))


def _offset(value):
    value = value.upper()
    if value in {"Z", "UTC", "GMT"}:
        return timezone.utc, "UTC+00:00"
    value = re.sub(r"^(?:UTC|GMT)", "", value)
    match = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", value)
    if not match:
        raise ValueError("Publication timezone needs an explicit offset")
    hours, minutes = int(match[2]), int(match[3])
    if hours > 14 or minutes > 59 or hours == 14 and minutes:
        raise ValueError("Publication timezone offset is invalid")
    if match[1] == "-" and hours == minutes == 0:
        # RFC3339 -00:00 explicitly represents an unknown local offset.
        raise ValueError("Negative zero is not a known publication timezone")
    total = (hours * 60 + minutes) * (-1 if match[1] == "-" else 1)
    return timezone(timedelta(minutes=total)), f"UTC{'-' if total < 0 else '+'}{hours:02d}:{minutes:02d}"


def parse_english_publication_display(display):
    """Return (Beijing instant, day, precision, explicit source timezone).

    Missing timezone or date-only fields retain their local calendar day and
    precision, with no instant.  Callers must keep these candidates pending.
    """
    if not isinstance(display, str) or not 1 <= len(display) <= 80:
        raise ValueError("English publication display must be bounded text")
    match = _DISPLAY.fullmatch(display)
    if not match:
        raise ValueError("Unsupported English publication display")
    try:
        calendar = _calendar(match["calendar"])
        if match["hour"] is None:
            return None, calendar.isoformat(), "day", "unknown"
        hour, minute, second = int(match["hour"]), int(match["minute"]), int(match["second"] or 0)
        if match["meridiem"]:
            if not 1 <= hour <= 12:
                raise ValueError("Invalid twelve-hour publication clock")
            hour = hour % 12 + (12 if match["meridiem"].upper() == "PM" else 0)
        precision = "second" if match["second"] is not None else "minute"
        local = datetime(calendar.year, calendar.month, calendar.day, hour, minute, second)
        if not match["zone"]:
            return None, calendar.isoformat(), precision, "unknown"
        offset, source_timezone = _offset(match["zone"])
        stamp = local.replace(tzinfo=offset).astimezone(CN)
        return stamp.isoformat(), stamp.date().isoformat(), precision, source_timezone
    except (KeyError, TypeError, OverflowError):
        raise ValueError("English publication calendar or clock is invalid") from None


def english_publication_options(content, target_day):
    """Find adjacent, explicitly labeled publication fields, never event dates."""
    if not isinstance(content, str) or not isinstance(target_day, str):
        raise ValueError("Publication options need source text and an ISO day")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", target_day):
        raise ValueError("Publication options need an ISO day")
    date.fromisoformat(target_day)
    rows = []
    for match in _FIELD.finditer(content[:6000]):
        start, end = match.span("display")
        display = content[start:end]
        try:
            stamp, found_day, precision, source_timezone = parse_english_publication_display(display)
        except ValueError:
            continue
        identity = json.dumps([start, end, display, source_timezone], ensure_ascii=False, separators=(",", ":"))
        rows.append({"option_id": "pub-en-" + sha256(identity.encode()).hexdigest()[:16],
            "publication": {"kind": "published", "display": display, "start": start, "end": end, "timezone": source_timezone},
            "published_at": stamp, "published_date": found_day, "publication_precision": precision,
            "eligible": stamp is not None and found_day == target_day,
            "basis": "explicit_english_publication_label_and_offset_machine_check" if stamp is not None else "explicit_english_publication_timezone_unverified",
            "context": content[max(0, start - 60):min(len(content), end + 80)]})
        if len(rows) >= 16:
            break
    instants = {row["published_at"] for row in rows if row["published_at"] is not None}
    if len(instants) > 1:
        for row in rows:
            row.update(eligible=False, conflict=True)
    return rows
