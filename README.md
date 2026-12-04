# Paris Reading Week fare tracker

Checks round-trip Toronto → Paris fares once a day, saves every result, and shows the trend on a web page.
Runs for free on GitHub: GitHub Actions does the daily check, and GitHub Pages hosts the dashboard. You don't need Vercel or a server.

```
tracker.py                    fetches prices, appends to docs/data/prices.json, writes alert.md on a new low
config.json                   routes, date pairs, currency, target price, book-by date
.github/workflows/track.yml   daily schedule; commits the data and opens an issue when a fare hits the target
docs/index.html               the dashboard (static page that reads docs/data/prices.json)
tests/                        offline fixture and unit tests
```

## Setup (about 10 minutes)

1. **Get a SerpApi key** (free plan: 250 searches a month). Sign up at serpapi.com and copy the key from your dashboard.
   The default config checks 5 date pairs once a day, which is about 155 searches a month.
2. **Create an empty GitHub repo** and push this folder to it:
   ```bash
   git init -b main && git add . && git commit -m "Fare tracker"
   git remote add origin https://github.com/<you>/paris-fare-tracker.git
   git push -u origin main
   ```
3. **Add the key as a secret**: repo → Settings → Secrets and variables → Actions → New repository secret.
   Name `SERPAPI_KEY`, value your key.
4. **Turn on Pages**: Settings → Pages → Source "Deploy from a branch" → branch `main`, folder `/docs`.
5. **Run it once now**: Actions tab → "Track fares" → Run workflow. When it finishes, open
   `https://<you>.github.io/paris-fare-tracker/`. The first run also saves Google's own price-history graph for each
   date pair, so you get some trend right away (tick "Overlay Google's price history").

After that it runs every day at 8:17 a.m. Toronto time.

## Alerts

When the cheapest **nonstop** fare for any date pair drops to or below `target_price` and is the lowest ever seen for that
pair, the workflow opens a GitHub issue. GitHub emails you about new issues in your own repo, so that's your alert.
Set `"alert_on": "any"` to alert on fares with stops too.

## Changing what it tracks

Edit `config.json`:

- `pairs`: `[depart, return]` dates. Each pair costs one search per run.
- `routes`: add another origin, e.g. `DTW`, or set `"destination": "CDG,ORY"` to include Orly.
- `target_price`, `book_by`: drive the alert, the target line on the chart and the countdown badge.
- Schedule: the `cron` line in `.github/workflows/track.yml`. Twice a day with 5 pairs would exceed the free SerpApi plan.

## Running locally

```bash
SERPAPI_KEY=... python tracker.py          # Python 3.10+, standard library only
python -m http.server -d docs 8000         # then open http://localhost:8000
python tracker.py --fixture tests/fixture_serpapi.json --out /tmp/test.json   # offline dry run
python -m pytest tests
```

## No-key mode (fallback)

With no `SERPAPI_KEY` secret, the workflow installs `fast-flights` and scrapes Google Flights directly. It's free,
but Google often blocks or serves consent pages to cloud servers like GitHub's, and the library disables TLS
certificate checks for its requests. Use it for local experiments; use SerpApi for the scheduled job.

## Hosting elsewhere

The dashboard is one static HTML file plus a JSON file, so any static host works. For Vercel: import the repo,
set the root directory to `docs`, framework "Other", no build command. Each daily data commit then redeploys it.
The GitHub Action still does the tracking either way.

## Notes

- Prices are round trip for one adult in economy, in CAD, as Google Flights shows them with `gl=ca`.
- "Nonstop" means the outbound leg has no stops. Google prices round trips from the outbound side, so the return
  leg is whatever Google pairs with it; check the return before booking.
- Google's verdict (low/typical/high) and typical range come from Google Flights' price insights.
- Book on the airline's own site. The tracker only finds prices; it never books anything.
