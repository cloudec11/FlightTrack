#!/usr/bin/env python3
"""Track round-trip flight prices and append them to docs/data/prices.json.

Providers:
  serpapi       Google Flights results through SerpApi (needs SERPAPI_KEY). Default.
  fast-flights  Scrapes Google Flights directly with the fast-flights library. No key,
                but Google may block cloud IPs, so treat it as a fallback.

Usage:
  python tracker.py                      # uses SERPAPI_KEY if set, else fast-flights
  python tracker.py --provider serpapi
  python tracker.py --fixture tests/fixture_serpapi.json   # offline dry run
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
DATA_PATH = ROOT / "docs" / "data" / "prices.json"
ALERT_PATH = ROOT / "alert.md"

CABINS = {"economy": 1, "premium-economy": 2, "business": 3, "first": 4}


# ---------------------------------------------------------------- helpers

def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def pair_key(origin: str, dest: str, depart: str, ret: str) -> str:
    return f"{origin}-{dest} {depart} > {ret}"


def money(text) -> int | None:
    """'CA$1,234' -> 1234. Ints pass through."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return int(text)
    digits = re.sub(r"[^\d]", "", str(text))
    return int(digits) if digits else None


def load_json(path: Path, default):
    if path.exists():
        with path.open(encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    tmp.replace(path)


# ---------------------------------------------------------------- serpapi

def serpapi_fetch(cfg, origin, dest, depart, ret, api_key) -> dict:
    params = {
        "engine": "google_flights",
        "departure_id": origin,
        "arrival_id": dest,
        "outbound_date": depart,
        "return_date": ret,
        "type": 1,
        "currency": cfg["currency"],
        "gl": cfg.get("country", "ca"),
        "hl": "en",
        "adults": cfg.get("adults", 1),
        "travel_class": CABINS[cfg.get("cabin", "economy")],
        "sort_by": 2,  # price
        "api_key": api_key,
    }
    url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=90) as r:
        data = json.load(r)
    if "error" in data:
        raise RuntimeError(data["error"])
    return data


def parse_serpapi(data: dict) -> dict:
    options = []
    for opt in (data.get("best_flights") or []) + (data.get("other_flights") or []):
        price = money(opt.get("price"))
        segs = opt.get("flights") or []
        if price is None or not segs:
            continue
        airlines = sorted({s.get("airline", "?") for s in segs})
        options.append({
            "price": price,
            "airlines": ", ".join(airlines),
            "flights": " / ".join(s.get("flight_number", "") for s in segs),
            "stops": len(segs) - 1,
            "departs": segs[0].get("departure_airport", {}).get("time"),
            "duration_min": opt.get("total_duration"),
        })
    insights = data.get("price_insights") or {}
    typical = insights.get("typical_price_range") or [None, None]
    return {
        "options": options,
        "price_level": insights.get("price_level"),
        "typical_low": typical[0],
        "typical_high": typical[1],
        "history": insights.get("price_history") or [],
    }


# ---------------------------------------------------------------- fast-flights

def fast_flights_fetch(cfg, origin, dest, depart, ret) -> dict:
    # Pinned to fast-flights 2.2 (see requirements.txt); later majors changed the API.
    from fast_flights import FlightData, Passengers, create_filter
    from fast_flights.core import get_flights_from_filter

    flt = create_filter(
        flight_data=[
            FlightData(date=depart, from_airport=origin, to_airport=dest),
            FlightData(date=ret, from_airport=dest, to_airport=origin),
        ],
        trip="round-trip",
        seat=cfg.get("cabin", "economy"),
        passengers=Passengers(adults=cfg.get("adults", 1)),
    )
    # mode="common" only: the library's "fallback" mode sends the query to a third-party service.
    res = get_flights_from_filter(flt, currency=cfg["currency"], mode="common")
    options = []
    for f in res.flights:
        price = money(f.price)
        if not price:
            continue
        options.append({
            "price": price,
            "airlines": f.name,
            "flights": "",
            "stops": f.stops if isinstance(f.stops, int) else None,
            "departs": f.departure,
            "duration_min": None,
        })
    level = (res.current_price or "").lower() or None
    return {"options": options, "price_level": level,
            "typical_low": None, "typical_high": None, "history": []}


# ---------------------------------------------------------------- core

def summarize(parsed: dict) -> dict:
    opts = parsed["options"]
    cheapest = min(opts, key=lambda o: o["price"]) if opts else None
    nonstop = [o for o in opts if o["stops"] == 0]
    cheapest_ns = min(nonstop, key=lambda o: o["price"]) if nonstop else None
    return {
        "cheapest": cheapest,
        "cheapest_nonstop": cheapest_ns,
        "price_level": parsed["price_level"],
        "typical_low": parsed["typical_low"],
        "typical_high": parsed["typical_high"],
        "options_count": len(opts),
    }


def check_alert(cfg, prior_obs, key, obs) -> str | None:
    """Alert on a new all-time low for this date pair at or under target_price."""
    target = cfg.get("target_price")
    field = "cheapest_nonstop" if cfg.get("alert_on", "nonstop") == "nonstop" else "cheapest"
    cur = (obs.get(field) or {}).get("price")
    if target is None or cur is None or cur > target:
        return None
    previous = [(o.get(field) or {}).get("price") for o in prior_obs if o["key"] == key]
    previous = [p for p in previous if p is not None]
    if previous and cur >= min(previous):
        return None
    o = obs[field]
    return (f"- **{key}**: {cfg['currency']} {cur} on {o['airlines']} "
            f"({'nonstop' if o['stops'] == 0 else str(o['stops']) + ' stop(s)'}), "
            f"departs {o['departs']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", choices=["serpapi", "fast-flights"])
    ap.add_argument("--fixture", type=Path, help="parse a saved SerpApi JSON instead of calling the API")
    ap.add_argument("--out", type=Path, default=DATA_PATH, help="data file (default docs/data/prices.json)")
    args = ap.parse_args()

    cfg = load_json(CONFIG_PATH, None)
    if cfg is None:
        sys.exit("config.json not found")

    api_key = os.environ.get("SERPAPI_KEY", "").strip()
    provider = args.provider or ("serpapi" if api_key or args.fixture else "fast-flights")
    if provider == "serpapi" and not api_key and not args.fixture:
        sys.exit("SERPAPI_KEY is not set")

    db = load_json(args.out, {"observations": [], "google_history": {}})
    prior = list(db["observations"])
    ts = now_iso()
    alerts, failures = [], 0

    for route in cfg["routes"]:
        o, d = route["origin"], route["destination"]
        for depart, ret in route["pairs"]:
            key = pair_key(o, d, depart, ret)
            try:
                if args.fixture:
                    parsed = parse_serpapi(load_json(args.fixture, {}))
                elif provider == "serpapi":
                    parsed = parse_serpapi(serpapi_fetch(cfg, o, d, depart, ret, api_key))
                else:
                    parsed = fast_flights_fetch(cfg, o, d, depart, ret)
            except Exception as e:  # keep going for the other pairs
                failures += 1
                print(f"[fail] {key}: {e}", file=sys.stderr)
                continue

            obs = {"ts": ts, "key": key, "origin": o, "destination": d,
                   "depart": depart, "return": ret, "provider": provider, **summarize(parsed)}
            db["observations"].append(obs)
            if parsed["history"]:
                db["google_history"][key] = parsed["history"]

            c, n = obs["cheapest"], obs["cheapest_nonstop"]
            print(f"[ok] {key}: cheapest {c and c['price']}  nonstop {n and n['price']}  "
                  f"level {obs['price_level']}")
            if msg := check_alert(cfg, prior, key, obs):
                alerts.append(msg)
            if not args.fixture:
                time.sleep(2)

    db["updated"] = ts
    db["settings"] = {k: cfg.get(k) for k in ("currency", "target_price", "book_by", "alert_on")}
    save_json(args.out, db)

    if alerts:
        ALERT_PATH.write_text(
            f"Fares at or under your target ({cfg['currency']} {cfg['target_price']}):\n\n"
            + "\n".join(alerts)
            + "\n\nBook on the airline's own site and check the fare rules before paying.\n",
            encoding="utf-8")
        print(f"{len(alerts)} alert(s) written to {ALERT_PATH.name}")
    elif ALERT_PATH.exists():
        ALERT_PATH.unlink()

    total = sum(len(r["pairs"]) for r in cfg["routes"])
    return 1 if failures == total else 0


if __name__ == "__main__":
    sys.exit(main())
