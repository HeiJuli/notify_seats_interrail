"""Check SNCB International (b-europe) for Interrail pass-holder seats and push an ntfy alert.

Covers Eurostar (site "eurostar") and TGV/ICE France-Germany, e.g. Paris-Saarbruecken (site "tgv").
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

SITES = {
    "eurostar": "https://www.b-europe.com/EN/Booking/Pass#TravelWish",
    "tgv": "https://travel.b-europe.com/Eurail-GE/en/booking-tgv#TravelWish",
}
TOPIC = os.environ["NTFY_TOPIC"].strip()
CFG = json.loads(os.environ["WATCH_CONFIG"])
TEST = os.environ.get("TEST_MODE", "").lower() == "true"
DEBUG = Path("debug")
DEBUG.mkdir(exist_ok=True)

TIME_RE = re.compile(r"\b([01]?\d|2[0-3])[:h.]([0-5]\d)\b")
PRICE_RE = re.compile(r"€\s?\d+|\d+[.,]\d{2}\s?€|EUR\s?\d+", re.I)
SOLD_OUT_RE = re.compile(r"sold out|not available|unavailable|no seats|no places|uitverkocht|ausgebucht", re.I)


def rx(*words):
    return re.compile("|".join(words), re.I)


def notify(title, body, priority="high", click=SITES["eurostar"]):
    req = urllib.request.Request(
        f"https://ntfy.sh/{TOPIC}",
        data=body.encode("utf-8"),
        headers={"Title": title, "Priority": priority, "Tags": "train", "Click": click},
    )
    urllib.request.urlopen(req, timeout=20)


def visible(candidates, timeout=2500):
    """Return the first candidate locator that becomes visible, else None."""
    for loc in candidates:
        try:
            el = loc.first
            el.wait_for(state="visible", timeout=timeout)
            return el
        except Exception:
            continue
    return None


def accept_cookies(page):
    btn = visible([page.get_by_role("button", name=rx("accept all", "accept", "agree", "allow all"))], 5000)
    if btn:
        btn.click()
        page.wait_for_timeout(1000)


def pick_station(page, label, name):
    field = visible([
        page.get_by_label(label), page.get_by_placeholder(label),
        page.get_by_role("combobox", name=label), page.get_by_role("textbox", name=label),
    ])
    if not field:
        raise RuntimeError(f"station field not found for '{name}'")
    field.click()
    field.fill("")
    field.press_sequentially(name, delay=80)
    word = name.split()[0][:5]  # prefix copes with umlauts/suffixes, e.g. "Saarb"
    option = visible([
        page.get_by_role("option", name=re.compile(re.escape(word), re.I)),
        page.locator("li", has_text=word),
    ], 6000)
    if option:
        option.click()
    else:
        field.press("ArrowDown")
        field.press("Enter")


def dump_fields(page):
    """Print every visible form field so a failed run's log shows what the page offers."""
    rows = page.evaluate("""() => [...document.querySelectorAll('input,select,button,[role=combobox]')]
        .filter(e => e.offsetParent !== null)
        .map(e => [e.tagName, e.type || '', 'id=' + e.id, 'name=' + (e.name || ''),
                   'ph=' + (e.getAttribute('placeholder') || ''), 'aria=' + (e.getAttribute('aria-label') || ''),
                   'label=' + (e.labels && e.labels[0] ? e.labels[0].innerText.trim() : ''),
                   'text=' + (e.innerText || '').trim().slice(0, 30)].join(' | '))""")
    print("VISIBLE FORM FIELDS:\n" + "\n".join(rows))


def set_date(page, date):
    field = visible([
        page.locator('input[type="date"]'),
        page.locator('input[name*="date" i], input[id*="date" i], input[aria-label*="date" i], '
                     'input[placeholder*="date" i], input[class*="date" i]'),
        page.locator('[class*="date" i] input, [class*="calendar" i] input'),
        page.get_by_label(rx(r"\bdate\b", "datum", "outbound", "travel day", "when")),
        page.get_by_placeholder(rx(r"\bdate\b", "datum", "dd", "jj")),
    ])
    if not field:
        dump_fields(page)
        raise RuntimeError("date field not found (field list printed in the run log)")
    is_native = (field.get_attribute("type") or "") == "date"
    text = date.isoformat() if is_native else date.strftime(CFG.get("date_format", "%d/%m/%Y"))
    try:
        field.fill(text, timeout=3000)
    except Exception:  # read-only date pickers: set the value directly and fire change events
        field.evaluate("""(el, v) => { el.removeAttribute('readonly'); el.value = v;
            el.dispatchEvent(new Event('input', {bubbles: true}));
            el.dispatchEvent(new Event('change', {bubbles: true})); }""", text)
    try:
        field.press("Escape")
    except Exception:
        pass
    print(f"date field set to {text}, now shows: {field.input_value()!r}")


def set_class(page):
    label = rx("1st", "first") if str(CFG.get("pass_class", 2)) == "1" else rx("2nd", "second")
    el = visible([page.get_by_role("radio", name=label), page.get_by_label(label)], 1500)
    if el:
        try:
            el.check()
        except Exception:
            el.click()


def site_url(s):
    return s.get("url") or SITES[s.get("site", "eurostar")]


def run_search(page, s):
    page.goto(site_url(s), wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3000)
    accept_cookies(page)
    pick_station(page, rx("from", "origin", "departure station"), s["from"])
    pick_station(page, rx(r"\bto\b", "destination", "arrival station"), s["to"])
    set_date(page, dt.date.fromisoformat(s["date"]))
    set_class(page)
    btn = visible([page.get_by_role("button", name=rx("search", "find", "show trains"))])
    if not btn:
        dump_fields(page)
        raise RuntimeError("search button not found (field list printed in the run log)")
    btn.click()
    page.wait_for_load_state("networkidle", timeout=45000)
    page.wait_for_timeout(4000)
    return page.inner_text("body")


def parse(text, earliest, latest):
    """Very rough: each departure time starts a block; a price without 'sold out' = free."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    starts = [i for i, l in enumerate(lines) if TIME_RE.match(l)]
    trains, k = [], 0
    while k < len(starts):
        i = starts[k]
        nxt = k + 1
        if nxt < len(starts) and starts[nxt] - i <= 3:  # skip the arrival time
            nxt += 1
        end = starts[nxt] if nxt < len(starts) else min(len(lines), i + 15)
        block = " | ".join(lines[i:end])
        hh, mm = TIME_RE.match(lines[i]).groups()
        t = f"{int(hh):02d}:{mm}"
        free = bool(PRICE_RE.search(block)) and not SOLD_OUT_RE.search(block)
        trains.append((t, free))
        k = nxt
    return [tr for tr in trains if earliest <= tr[0] <= latest]


def main():
    found, report, errors = [], [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(
            locale="en-GB", timezone_id="Europe/Brussels", viewport={"width": 1280, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        )
        for n, s in enumerate(CFG["searches"], 1):
            label = f"{s['from']} -> {s['to']} {s['date']}"
            tag = f"{n}_{s['from']}-{s['to']}".replace(" ", "_")
            page = ctx.new_page()
            try:
                text = run_search(page, s)
                (DEBUG / f"{tag}.txt").write_text(text)
                trains = parse(text, s.get("earliest", "00:00"), s.get("latest", "23:59"))
                if not trains:
                    raise RuntimeError("no trains recognised on the results page")
                report.append(f"{label}: " + ", ".join(f"{t} {'FREE' if f else 'full'}" for t, f in trains))
                free = [t for t, f in trains if f]
                if free:
                    found.append((f"{label}: {', '.join(free)}", site_url(s)))
            except Exception as e:
                errors.append(f"{label}: ERROR {e}")
            finally:
                try:
                    page.screenshot(path=str(DEBUG / f"{tag}.png"), full_page=True)
                    (DEBUG / f"{tag}.html").write_text(page.content())
                except Exception:
                    pass
                page.close()
        browser.close()

    print("\n".join(report + errors))
    if found:
        notify("Interrail pass seats available!", "\n".join(f for f, _ in found) + "\nTap to book now", "urgent",
               click=found[0][1])
    if TEST:
        notify("Seat watch test run", "\n".join(report + errors) or "Nothing parsed", "default")
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
