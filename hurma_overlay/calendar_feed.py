"""Read the start and title of events from a bounded iCalendar response."""
import re
from datetime import datetime, timedelta
from PyQt6.QtCore import QDateTime, QTimeZone, QUrl


def feed_url(value):
    url = QUrl(value.strip(), QUrl.ParsingMode.StrictMode)
    if url.scheme() == "webcal":
        url.setScheme("https")
    if not url.isValid() or url.scheme() not in ("http", "https") or not url.host() or url.userInfo():
        raise ValueError("Нужна ссылка HTTPS, HTTP или webcal")
    return url


def instant(value, params):
    utc = value.endswith("Z")
    value = value.removesuffix("Z")
    fmt = {8:"%Y%m%d", 13:"%Y%m%dT%H%M", 15:"%Y%m%dT%H%M%S"}[len(value)]
    dt = datetime.strptime(value, fmt)
    zone = QTimeZone.utc() if utc else QTimeZone.systemTimeZone()
    if not utc and "TZID" in params:
        name = params["TZID"].strip('"').encode()
        zone = QTimeZone(name)
        if not zone.isValid():
            zone = QTimeZone(QTimeZone.windowsIdToDefaultIanaId(name))
        if not zone.isValid():
            raise ValueError("Unknown time zone")
    start = QDateTime(dt.date(), dt.time(), zone)
    if not start.isValid():
        raise ValueError("Invalid date")
    return start


def occurrences(event, now):
    start = instant(*event["DTSTART"])
    title = re.sub(r"\\([nN,;\\])", lambda m: " " if m[1] in "nN" else m[1],
                   event.get("SUMMARY", ("Событие",))[0]).strip()[:500] or "Событие"
    rule = dict(part.split("=",1) for part in event.get("RRULE", ("",))[0].split(";") if "=" in part)
    days = {"DAILY":1, "WEEKLY":7}.get(rule.get("FREQ"))
    if not days or "BYDAY" in rule:
        yield start.toSecsSinceEpoch(), title
        return
    step = days * max(1, int(rule.get("INTERVAL",1)))
    end = now+366*86400
    if "UNTIL" in rule:
        end = min(end, instant(rule["UNTIL"], event["DTSTART"][1]).toSecsSinceEpoch())
    first = max(0, ((now-start.toSecsSinceEpoch())//86400-31)//step)
    for i in range(first, min(first+405, int(rule.get("COUNT",first+405)))):
        stamp = start.addDays(i*step).toSecsSinceEpoch()
        if stamp>end:
            break
        if stamp not in event.get("excluded", set()):
            yield stamp,title


def parse_calendar(data, now):
    from .native import optional
    records = optional("calendar", data=data)
    if records is None:
        return parse_python(data, now)
    events, skipped = [], 0
    for event in records:
        try:
            event["excluded"] = {instant(date, params).toSecsSinceEpoch()
                                 for value, params in event.pop("EXDATE", [])
                                 for date in value.split(",")}
            events.extend(occurrences(event, now))
        except (KeyError, ValueError, OverflowError):
            skipped += 1
        if len(events) > 20000:
            raise ValueError("Calendar too large")
    return sorted(events), skipped


def parse_python(data, now):
    text = re.sub(r"\r?\n[ \t]", "", data.decode("utf-8-sig"))
    if "BEGIN:VCALENDAR" not in text or "END:VCALENDAR" not in text:
        raise ValueError("Invalid iCalendar")
    events, skipped = [], 0
    event = None
    for line in text.splitlines():
        if line == "BEGIN:VEVENT":
            event = {}
        elif line == "END:VEVENT" and event is not None:
            if event.get("STATUS", ("",))[0] != "CANCELLED":
                try:
                    events.extend(occurrences(event, now))
                except (KeyError, ValueError, OverflowError):
                    skipped += 1
            if len(events)>20000:
                raise ValueError("Calendar too large")
            event = None
        elif event is not None:
            prop, _, value = line.partition(":")
            key, *options = prop.split(";")
            params = dict(p.split("=",1) for p in options if "=" in p)
            if key == "EXDATE":
                for date in value.split(","):
                    event.setdefault("excluded",set()).add(instant(date,params).toSecsSinceEpoch())
            elif key in ("SUMMARY","DTSTART","RRULE","STATUS"):
                event[key] = value,params
    return sorted(events), skipped

