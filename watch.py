"""Watch b-europe (SNCB International) for Interrail Pass 2nd class seats and push an ntfy alert.

How it works:
1. Opens the b-europe pass booking page once in a real browser and fills the form
   (single trip, Interrail Pass 2nd class, country of residence), which sets up a session.
2. Captures the JSON search request the page sends (ShowTrainSelectionOutbound) and replays it
   for every configured trip, date and time slot.
3. Reads availability from the JSON: a train is FREE when it has a 2nd class offer with the
   "Interrail Pass 2nd class" reduction applied.

One page covers Eurostar (e.g. London-Paris, Brussels-London) and TGV/ICE France-Germany
(e.g. Paris Est-Saarbruecken).
"""
import datetime as dt
import json
import os
import re
import sys
import unicodedata
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "https://www.b-europe.com/EN/Booking/Pass#TravelWish"
PASS_CODE = "IR2"  # Interrail Pass 2nd class (other options on the site: IR1, ER1, ER2)
PASS_LABEL = "Interrail Pass 2nd class"
SEARCH_ENDPOINT = "ShowTrainSelectionOutbound"
MAX_PAGES_PER_SEARCH = 10  # each request returns a few trains around a given hour

# Local runs: without NTFY_TOPIC, notifications are printed instead of sent; without WATCH_CONFIG,
# the trips are read from config.local.json (or the file named in WATCH_CONFIG_FILE).
TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
CFG = json.loads(os.environ.get("WATCH_CONFIG")
                 or Path(os.environ.get("WATCH_CONFIG_FILE", "config.local.json")).read_text())
TEST = os.environ.get("TEST_MODE", "").lower() == "true"
DEBUG = Path("debug")
STATE_FILE = Path("state/alerted.json")
CODE_RE = re.compile(r"^[A-Z]{5}$")


def notify(title, body, priority="high", tags="train"):
    if not TOPIC:
        print(f"\n[notification] {title}\n{body}\n")
        return
    req = urllib.request.Request(
        f"https://ntfy.sh/{TOPIC}",
        data=body.encode("utf-8"),
        headers={"Title": title, "Priority": priority, "Tags": tags, "Click": URL},
    )
    urllib.request.urlopen(req, timeout=20)


def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def hhmm(label):
    h, m = re.match(r"(\d{1,2}):(\d{2})", label).groups()
    return f"{int(h):02d}:{m}"


# ---------------------------------------------------------------- browser part


def suggestions(page, field_sel, text):
    """Type into a station field and return the visible autocomplete suggestions as [(code, text)]."""
    f = page.locator(field_sel)
    f.click()
    f.fill("")
    f.press_sequentially(text, delay=60)
    try:
        page.locator(".autocomplete-suggestion[data-rcode]:visible").first.wait_for(timeout=6000)
    except Exception:
        return []
    return page.evaluate("""() => [...document.querySelectorAll('.autocomplete-suggestion[data-rcode]')]
        .filter(e => e.offsetParent !== null).map(e => [e.dataset.rcode, e.innerText.replace(/\\n/g, ' / ')])""")


def resolve_station(page, name):
    """Station name (or 5-letter code like FRPST) -> (code, display name)."""
    if CODE_RE.match(name):
        return name, name
    found = []
    # The site's search needs umlauts ("Saarbrücken"); a short prefix ("Saarbr") avoids that problem.
    for text in dict.fromkeys([name, name.split()[0][:6]]):
        found = suggestions(page, "#departure-station", text)
        if found:
            break
    if not found:
        raise RuntimeError(f"station '{name}' not found on b-europe (try another spelling or the 5-letter code)")
    want = norm(name)
    for code, text in found:
        if norm(text).startswith(want):
            return code, text
    for code, text in found:
        if want in norm(text):
            return code, text
    return found[0]


def pick_station(page, field_sel, name, code):
    for text in ([name] if not CODE_RE.match(name) else []) + [code]:
        suggestions(page, field_sel, text)
        opt = page.locator(f'.autocomplete-suggestion[data-rcode="{code}"]:visible').first
        if opt.count():
            opt.click()
            page.wait_for_timeout(400)
            if page.locator(field_sel).get_attribute("data-station-rcode") == code:
                return
    raise RuntimeError(f"could not select station {name} ({code}) in the form")


def pick_date(page, date):
    page.locator("#departure-date").click()
    day = page.locator(f'button.pika-day[data-pika-year="{date.year}"]'
                       f'[data-pika-month="{date.month - 1}"][data-pika-day="{date.day}"]').first
    for _ in range(14):
        if day.is_visible():
            break
        page.locator(".pika-next:visible").first.click()
        page.wait_for_timeout(250)
    day.click()
    page.wait_for_timeout(500)


def pick_pass(page, residence):
    page.locator(".cardOverviewSelector .rt-passenger-card-info__preview").first.click()
    page.locator("select.reductionCardSelector").first.select_option(PASS_CODE)
    page.wait_for_timeout(600)
    country = page.locator(".sel-reductioncard-residence-country-input").first
    if country.is_visible():
        country.click()
        country.fill("")
        country.press_sequentially(residence, delay=60)
        page.locator(".autocomplete-suggestion:visible").first.wait_for(timeout=6000)
        page.locator(".autocomplete-suggestion:visible").first.click()
        page.wait_for_timeout(400)
    page.locator("button.submitReductionCards").first.click()
    page.wait_for_timeout(400)
    summary = page.locator(".cardOverviewSelector").first.inner_text()
    if PASS_LABEL.lower() not in summary.lower():
        raise RuntimeError(f"pass not selected, form shows: {summary.strip()!r}")


def open_session(page, first):
    """Fill the form once and return (url, headers, body) of the JSON search request."""
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    page.locator("#departure-station").wait_for(timeout=30000)
    page.wait_for_timeout(2000)
    page.locator("label", has=page.locator("input[name=TravelType][value='0']")).click()  # Single
    pick_station(page, "#departure-station", first["from"], first["from_code"])
    pick_station(page, "#return-station", first["to"], first["to_code"])
    pick_date(page, first["date_obj"])
    pick_pass(page, CFG.get("residence_country", "Germany"))
    show = page.locator("#ShowOutboundActionId")
    if show.get_attribute("disabled"):
        raise RuntimeError("'Show trains' is still disabled after filling the form (see debug screenshot)")
    with page.expect_response(lambda r: SEARCH_ENDPOINT in r.url, timeout=150000) as info:
        show.click()
    req = info.value.request
    headers = {k: v for k, v in req.headers.items() if k.lower() in ("content-type", "x-requested-with", "accept")}
    return req.url, headers, json.loads(req.post_data)


# ---------------------------------------------------------------- JSON part


def query(page, url, headers, template, origin, destination, date, hour):
    body = json.loads(json.dumps(template))
    body["origin"], body["destination"] = origin, destination
    body["travelType"] = 0
    body["comfortClass"] = 2
    body["departurePreference"].update({"date": date.strftime("%d/%m/%Y"), "time": hour, "timePreference": 0})
    for member in body["partyMembers"]:
        for card in member["reductCards"]:
            card["code"] = PASS_CODE
    r = page.request.post(url, data=json.dumps(body), headers=headers, timeout=150000)
    if r.status != 200:
        raise RuntimeError(f"search request failed with HTTP {r.status}")
    data = r.json()
    if data.get("failure") or data.get("errorInfos"):
        raise RuntimeError(f"b-europe reported an error: {data.get('errorInfos') or data.get('backendExceptionInfo')}")
    return data


def trains_from(data, date):
    """Yield dicts per train on `date` from a ShowTrainSelectionOutbound response."""
    days = (data.get("trainSelectionZoneData") or {}).get("trainSelectionData", {}).get("days") or []
    for day in days:
        if not day.get("Day", "").startswith(date.isoformat()):
            continue
        for c in day.get("connections", []):
            seat = (c.get("secondClass") or {}).get("seat") or {}
            offers = [o for pg in seat.get("pages", []) for o in pg.get("connectionOffers", [])]
            pass_offers = [o for o in offers
                           if PASS_LABEL.lower() in str((o.get("getOfferDetailsResponse") or {})
                                                        .get("priceDetails", {}).get("appliedDiscountCards", "")).lower()]
            first = pass_offers[0] if pass_offers else None
            legs = (first or {}).get("getOfferDetailsResponse", {}).get("legs", []) if first else []
            yield {
                "dep": hhmm(c["departureTimeLabel"]),
                "arr": hhmm(c["arrivalTimeLabel"]),
                "changes": c.get("transfers", 0),
                "free": bool(pass_offers) and not c.get("isNotBookableSoldOut"),
                "not_yet": bool(c.get("isNotBookableYet")),
                "price": first.get("priceLabel") if first else None,
                "trains": " + ".join(l.get("trainLabel") or "" for l in legs if l.get("trainLabel")),
            }


def check(page, url, headers, template, s):
    """All trains for one configured search within its time window."""
    earliest, latest = s.get("earliest", "00:00"), s.get("latest", "23:59")
    hour, last_hour = int(earliest[:2]), int(latest[:2])
    seen = {}
    # Each request lists a few trains around the requested hour; step through the window.
    for _ in range(MAX_PAGES_PER_SEARCH):
        data = query(page, url, headers, template, s["from_code"], s["to_code"], s["date_obj"], hour)
        batch = list(trains_from(data, s["date_obj"]))
        for t in batch:
            seen[t["dep"]] = t
        later = [int(t["dep"][:2]) for t in batch if int(t["dep"][:2]) >= hour]
        hour = max([hour + 2] + [h + 1 for h in later])
        if hour > last_hour or hour > 23:
            break
    max_changes = s.get("max_changes")
    return [t for t in sorted(seen.values(), key=lambda t: t["dep"])
            if earliest <= t["dep"] <= latest and (max_changes is None or t["changes"] <= max_changes)]


# ---------------------------------------------------------------- main


def load_state():
    try:
        return set(json.loads(STATE_FILE.read_text()).get("alerted", []))
    except Exception:
        return set()


def save_state(alerted, error_notified):
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps({"alerted": sorted(alerted), "error_notified": error_notified}))


def main():
    today = dt.date.today()
    searches = []
    for s in CFG["searches"]:
        s = dict(s)
        s["date_obj"] = dt.date.fromisoformat(s["date"])
        if s["date_obj"] >= today:
            searches.append(s)
    if not searches:
        print("All configured dates are in the past - nothing to do.")
        return

    try:
        prev_error_notified = json.loads(STATE_FILE.read_text()).get("error_notified", False)
    except Exception:
        prev_error_notified = False
    alerted = load_state()
    report, errors, new_free, still_free = [], [], [], set()

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME_PATH") or None)
        ctx = browser.new_context(
            locale="en-GB", timezone_id="Europe/Brussels", viewport={"width": 1280, "height": 900},
        )
        page = ctx.new_page()
        try:
            page.goto(URL, wait_until="domcontentloaded", timeout=60000)
            page.locator("#departure-station").wait_for(timeout=30000)
            page.wait_for_timeout(2000)
            for s in searches:
                for side in ("from", "to"):
                    code, text = resolve_station(page, s[side])
                    s[f"{side}_code"] = code
                    print(f"station '{s[side]}' -> {code} {text}")
            url, headers, template = open_session(page, searches[0])
        except Exception as e:
            errors.append(f"setup: {e}")
            DEBUG.mkdir(exist_ok=True)
            try:
                page.screenshot(path=str(DEBUG / "setup.png"), full_page=True)
                (DEBUG / "setup.html").write_text(page.content())
            except Exception:
                pass
            searches = []

        for s in searches:
            label = f"{s['from']} -> {s['to']} {s['date']}"
            try:
                trains = check(page, url, headers, template, s)
                if not trains:
                    report.append(f"{label}: no trains with pass seats listed in {s.get('earliest', '00:00')}-{s.get('latest', '23:59')}")
                    continue
                parts = []
                for t in trains:
                    status = "FREE " + (t["price"] or "") if t["free"] else ("not on sale yet" if t["not_yet"] else "full")
                    parts.append(f"{t['dep']} {t['trains'] or ''} {status}".replace("  ", " ").strip())
                    if t["free"]:
                        key = f"{s['from_code']}-{s['to_code']}-{s['date']}-{t['dep']}"
                        still_free.add(key)
                        if key not in alerted:
                            new_free.append(f"{s['from']} -> {s['to']} {s['date']} {t['dep']} "
                                            f"{t['trains']} ({t['price']}, arr {t['arr']}, changes {t['changes']})")
                report.append(f"{label}: " + "; ".join(parts))
            except Exception as e:
                errors.append(f"{label}: ERROR {e}")
        browser.close()

    print("\n".join(report + errors))
    if new_free:
        notify("Interrail 2nd class pass seats available!", "\n".join(new_free) + "\nTap to book on b-europe", "urgent")
    if TEST:
        notify("Seat watch test run", "\n".join(report + errors) or "Nothing found", "default")
    elif errors and not prev_error_notified:
        notify("Seat watch is failing", "\n".join(errors)[:3500] + "\nCheck the GitHub Actions run log.", "default", "warning")
    # Remember what was alerted; trains that are no longer free are forgotten, so they alert again if seats reappear.
    save_state(still_free if not errors else (alerted | still_free), bool(errors))
    if errors and TEST:
        sys.exit(1)


if __name__ == "__main__":
    main()
