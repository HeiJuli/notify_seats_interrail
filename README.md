# Interrail pass-seat watcher

Checks SNCB International (b-europe.com) every ~30 min for **Interrail Pass 2nd class** pass-holder seats on Eurostar and TGV/ICE France–Germany trains, and pushes an alert to your phone when a train in your time window has seats.

How it works: the script fills in the b-europe pass booking form once (single trip, *Interrail Pass 2nd class*), then re-sends the site's own search request for each of your trips and reads the train list as JSON. A train counts as free when b-europe offers a 2nd class fare with the Interrail Pass 2nd class applied (e.g. €35 Eurostar, €20 TGV Paris–Saarbrücken).

## Setup (≈10 min, works from a phone browser)

1. **ntfy app** – install it (iOS/Android), tap **+**, subscribe to a hard-to-guess topic, e.g. `eurostar-watch-k8f3q7`. (Anyone who knows the topic name can read it, so keep it random.)
2. **GitHub** – create a repository and add `watch.py` and `.github/workflows/watch.yml`.
3. **Secrets** – Settings → Secrets and variables → Actions → New repository secret:
   - `NTFY_TOPIC` = your topic name
   - `WATCH_CONFIG` = your trips, for example:

```json
{
  "residence_country": "Germany",
  "searches": [
    {"from": "London", "to": "Paris Nord", "date": "2026-12-19", "earliest": "07:00", "latest": "21:00"},
    {"from": "Paris Est", "to": "Saarbrucken", "date": "2026-12-19", "earliest": "06:00", "latest": "22:00"},
    {"from": "Brussels", "to": "London", "date": "2027-01-14", "earliest": "07:00", "latest": "13:00", "max_changes": 0}
  ]
}
```

- `from` / `to`: station names as b-europe knows them (the run log shows which station each name was matched to). You can also give the 5-letter code directly: `GBSPX` London St Pancras, `FRPNO` Paris Nord, `FRPST` Paris Est, `DESBK` Saarbrücken Hbf, `BEBMI` Brussels-Midi, `NLASC` Amsterdam Centraal.
- `residence_country`: the country of residence b-europe asks for with an Interrail pass.
- `earliest` / `latest`: departure time window. `max_changes` (optional): `0` = direct trains only.
- Dates in the past are skipped automatically.

4. **Test** – Actions tab → *Interrail seat watch* → **Run workflow** (test = on). Within ~3 min you get a notification listing each train as FREE / full. Compare it with what b-europe shows you.

## Running locally

Put your trips in `config.local.json` (same format as `WATCH_CONFIG`; the file is gitignored), then:

```sh
pip install playwright && python -m playwright install chromium
TEST_MODE=true python watch.py
```

Without `NTFY_TOPIC` the notifications are printed instead of sent. Set `NTFY_TOPIC` to get them on your phone, or `WATCH_CONFIG_FILE` to use another config file.

## Alerts

- You get **one urgent alert per newly free train**. If that train sells out and seats come back later, you are alerted again.
- If the watcher breaks (e.g. b-europe changes its page), you get **one** "Seat watch is failing" notification, and the run log says why; on setup failures, screenshots are under the run's **Artifacts → debug**.
- "no trains with pass seats listed" means b-europe currently offers no pass-holder seats on any train in your window (this is how sold-out pass quotas show up).

## Good to know

- GitHub **disables scheduled workflows in public repos after 60 days without commits**. Push any small commit every month or so, or the watcher silently stops.
- In a public repo, run logs (which list your routes and dates) are visible to others. Use a private repo if that bothers you (free minutes are limited there: each run takes ~2–3 min).
- GitHub often runs scheduled jobs a few minutes late. Pass seats often reappear from cancellations, mostly in the final 1–2 weeks.
- When you've booked: remove the trip from `WATCH_CONFIG`, or Actions → *Interrail seat watch* → **⋯ → Disable workflow**.
