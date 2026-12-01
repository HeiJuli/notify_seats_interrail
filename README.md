# Interrail pass-seat watcher

Checks SNCB International (b-europe) every ~15 min for Eurostar and TGV/ICE France–Germany trains, and pushes an alert to your phone when an Interrail pass-holder seat is free in your time window.

## Setup (≈10 min, works from a phone browser)

1. **ntfy app** – install it (iOS/Android), tap **+**, subscribe to a hard-to-guess topic, e.g. `eurostar-watch-k8f3q7`.
2. **GitHub** – sign up at github.com, create a **public** repository (public = unlimited free run minutes; your details stay in secrets, not in the code).
3. **Add the files** – in the repo tap **Add file → Create new file**:
   - name `watch.py`, paste the script, commit
   - name `.github/workflows/watch.yml` (typing the slashes creates the folders), paste the workflow, commit
4. **Secrets** – Settings → Secrets and variables → Actions → New repository secret:
   - `NTFY_TOPIC` = your topic name
   - `WATCH_CONFIG` = your trips, for example:

```json
{
  "pass_class": 2,
  "date_format": "%d/%m/%Y",
  "searches": [
    {"site": "eurostar", "from": "Brussels", "to": "London", "date": "2027-03-14", "earliest": "07:00", "latest": "13:00"},
    {"site": "eurostar", "from": "London", "to": "Paris", "date": "2027-03-20", "earliest": "08:00", "latest": "15:00"},
    {"site": "tgv", "from": "Paris Est", "to": "Saarbrucken", "date": "2027-03-22", "earliest": "09:00", "latest": "20:00"}
  ]
}
```

`site`: `eurostar` for Eurostar trains, `tgv` for TGV/ICE between France and Germany (pass-holder fare €19). Write station names without umlauts (`Saarbrucken`); the script matches the first 5 letters.

5. **Test** – Actions tab → *Eurostar seat watch* → **Run workflow** (test = on). Within ~2 min you get a notification listing each train as FREE or full. Compare it with what b-europe shows you.

## If the test fails

The run turns red and GitHub emails you. Open the run → **Artifacts → debug** for screenshots of what the bot saw. Send me the error text or a screenshot and I'll adjust the script.

## When you've booked

Actions → *Eurostar seat watch* → **⋯ → Disable workflow**. Otherwise you'll keep getting alerts every 15 min while seats are free.

Notes: GitHub often runs scheduled jobs a few minutes late. Pass seats can also reappear from cancellations, mostly in the final 1–2 weeks.
