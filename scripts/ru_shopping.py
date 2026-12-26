#!/usr/bin/env python3
"""Read-only shopping scout & parcel tracker CLI (Python 3 stdlib only)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_LEDGER = Path.home() / ".local" / "share" / "ru-shopping" / "ledger.json"
DEFAULT_CACHE_TTL = 2700  # 45 minutes
__version__ = "1.0"

ROUTING_TABLE: dict[str, dict[str, list[str]]] = {
    "electronics": {
        "http": ["market.yandex.ru", "mvideo.ru"],
        "browser": ["ozon.ru", "dns-shop.ru", "citilink.ru"],
        "skip": ["megamarket.ru", "lamoda.ru", "myindia.ru"],
    },
    "everyday": {
        "http": ["market.yandex.ru"],
        "browser": ["ozon.ru", "wildberries.ru", "aliexpress.ru"],
        "skip": ["megamarket.ru", "lamoda.ru", "eda.yandex.ru", "myindia.ru"],
    },
    "pharmacy": {
        "http": ["market.yandex.ru"],
        "browser": ["apteka.ru", "ozon.ru"],
        "skip": ["megamarket.ru", "myindia.ru"],
    },
    "travel": {
        "http": ["aviasales.ru", "tutu.ru"],
        "browser": [],
        "skip": ["rzd.ru", "2gis.ru"],
    },
    "tracking": {
        "http": ["global.cainiao.com", "gdeposylka.ru", "fivepost.ru"],
        "passive": ["gmail"],
        "skip": ["pochta.ru", "cdek.ru", "myindia.ru"],
    },
}

MILESTONE_ORDER = {
    "created": 0,
    "shipped": 1,
    "in_transit": 2,
    "customs": 3,
    "arrived_ru": 4,
    "out_for_delivery": 5,
    "ready_for_pickup": 6,
    "delivered": 7,
    "exception": 8,
}

NOTIFY_MILESTONES = frozenset(
    {"shipped", "customs", "arrived_ru", "out_for_delivery", "ready_for_pickup", "exception"}
)

UNIT_PATTERNS: list[tuple[re.Pattern[str], str, float, str]] = [
    (re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:кг|kg)\b", re.I), "weight_g", 1000.0, "₽ / 100 г"),
    (re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:г|гр|грамм\w*|g)\b", re.I), "weight_g", 1.0, "₽ / 100 г"),
    (re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:л|литр\w*|l)\b", re.I), "volume_ml", 1000.0, "₽ / 100 мл"),
    (re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:мл|ml)\b", re.I), "volume_ml", 1.0, "₽ / 100 мл"),
    (re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:тб|tb)\b", re.I), "storage_gb", 1024.0, "₽ / ГБ"),
    (re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:гб|gb)\b", re.I), "storage_gb", 1.0, "₽ / ГБ"),
    (
        re.compile(
            r"(\d+(?:[.,]\d+)?)\s*(?:капсул\w*|капс\.?|таблет\w*|таб\.?|пакетик\w*|саше|порц\w*|шт\.?|pcs?|caps?|tabs?)\b",
            re.I,
        ),
        "count",
        1.0,
        "₽ / шт",
    ),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sanitize_no_proxy_env() -> None:
    """Drop malformed bare IPv6 entries in NO_PROXY that can break Python URL parsers."""
    for key in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(key)
        if not raw:
            continue
        cleaned: list[str] = []
        for entry in raw.split(","):
            item = entry.strip()
            if not item:
                continue
            if item.count(":") >= 2 and not item.startswith("["):
                continue
            cleaned.append(item)
        os.environ[key] = ",".join(cleaned)


def empty_ledger() -> dict[str, Any]:
    return {"version": 1, "watchlist": [], "parcels": [], "history": [], "cache": {}}


def load_ledger(path: Path) -> dict[str, Any]:
    if not path.exists():
        return empty_ledger()
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    base = empty_ledger()
    if isinstance(data, dict):
        base.update(data)
    return base


def save_ledger(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ledger.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        if os.name == "posix":
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
        if os.name == "posix":
            os.chmod(path, 0o600)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def parse_quantity(text: str) -> dict[str, Any] | None:
    """Extract normalized quantity (grams, ml, GB, or count) from a product title or spec."""
    # Check pack multiplier like "2 x 900 г" or "3х60 капсул"
    mult_match = re.search(r"(\d+)\s*[xх×*]\s*(\d+(?:[.,]\d+)?)", text, re.I)
    multiplier = 1.0
    search_text = text
    if mult_match:
        multiplier = float(mult_match.group(1))
        search_text = text[mult_match.start(2) :]

    for pattern, kind, factor, label in UNIT_PATTERNS:
        m = pattern.search(search_text)
        if not m:
            continue
        raw_val = float(m.group(1).replace(",", "."))
        if raw_val <= 0:
            continue
        base_amount = raw_val * factor * multiplier
        divisor = 100.0 if kind in ("weight_g", "volume_ml") else 1.0
        return {
            "kind": kind,
            "base_amount": round(base_amount, 4),
            "divisor": divisor,
            "unit_label": label,
            "matched": m.group(0),
            "multiplier": multiplier,
        }
    return None


def compute_unit_price(
    price: float, quantity_text: str, card_price: float | None = None
) -> dict[str, Any]:
    if price <= 0:
        raise ValueError("price must be positive")
    qty = parse_quantity(quantity_text)
    if not qty:
        raise ValueError(f"could not parse unit quantity from: {quantity_text!r}")
    units = qty["base_amount"] / qty["divisor"]
    reg_unit = round(price / units, 2)
    result: dict[str, Any] = {
        "price": round(price, 2),
        "quantity": qty,
        "unit_price": reg_unit,
        "unit_label": qty["unit_label"],
    }
    if card_price is not None and card_price > 0:
        result["card_price"] = round(card_price, 2)
        result["card_unit_price"] = round(card_price / units, 2)
        result["card_discount_pct"] = round((1.0 - card_price / price) * 100.0, 1)
    return result


def compare_offers(offers: list[dict[str, Any]], by_card: bool = False) -> list[dict[str, Any]]:
    evaluated: list[dict[str, Any]] = []
    for raw in offers:
        item = dict(raw)
        price = float(item["price"])
        card = float(item["card_price"]) if item.get("card_price") else None
        qty_src = str(item.get("quantity") or item.get("title") or "")
        flags: list[str] = []
        reviews = item.get("reviews")
        rating = item.get("rating")
        if reviews is not None and int(reviews) < 10:
            flags.append("low_reviews")
        if rating is not None and float(rating) < 4.5:
            flags.append("low_rating")
        if item.get("cross_border"):
            flags.append("cross_border")
        if card and price > 0 and (price - card) / price >= 0.05:
            flags.append("card_price_gap")

        try:
            up = compute_unit_price(price, qty_src, card)
            item["unit_price"] = up["unit_price"]
            item["unit_label"] = up["unit_label"]
            if "card_unit_price" in up:
                item["card_unit_price"] = up["card_unit_price"]
                item["card_discount_pct"] = up["card_discount_pct"]
        except ValueError:
            item["unit_price"] = None
            item["unit_label"] = None

        item["flags"] = flags
        evaluated.append(item)

    def sort_key(x: dict[str, Any]) -> tuple[int, float]:
        metric = x.get("card_unit_price") if (by_card and x.get("card_unit_price")) else x.get("unit_price")
        if metric is not None:
            return (0, float(metric))
        fallback = x.get("card_price") if (by_card and x.get("card_price")) else x.get("price")
        return (1, float(fallback))

    evaluated.sort(key=sort_key)
    return evaluated


def detect_carrier(track: str) -> str:
    code = track.strip().upper()
    if re.match(r"^(LP\d{14,}|CAINIAO|AENM|AE[A-Z]{2}\d+|ZA\d{9}HK|UB\d{9}YP)", code):
        return "cainiao"
    if re.match(r"^[A-Z]{2}\d{9}(CN|HK|SG|LV|EE|UZ|KZ)$", code):
        return "cainiao"
    if re.match(r"^\d{14}$", code):
        return "russian_post"
    if re.match(r"^[A-Z]{2}\d{9}[A-Z]{2}$", code):
        return "russian_post"
    if re.match(r"^9\d{10,12}$", code):
        return "5post"
    return "other"


def tracking_urls(track: str, carrier: str) -> list[str]:
    q = urllib.parse.quote(track.strip(), safe="")
    urls: list[str] = []
    if carrier == "cainiao":
        urls.append(f"https://global.cainiao.com/newDetail.htm?mailNoList={q}")
        urls.append(f"https://gdeposylka.ru/courier/cainiao/tracking/{q}")
    elif carrier == "russian_post":
        urls.append(f"https://gdeposylka.ru/courier/russian-post/tracking/{q}")
    elif carrier == "5post":
        urls.append(f"https://fivepost.ru/tracking/?id={q}")
        urls.append(f"https://gdeposylka.ru/courier/fivepost/tracking/{q}")
    elif carrier == "cdek":
        urls.append(f"https://gdeposylka.ru/courier/cdek/tracking/{q}")
    else:
        urls.append(f"https://gdeposylka.ru/tracking/{q}")
    return urls


def map_cainiao_milestone(desc: str, status_code: str = "") -> str:
    text = f"{status_code} {desc}".lower()
    if any(k in text for k in ("delivered", "вручено", "получено")):
        return "delivered"
    if any(k in text for k in ("ready for pickup", "пункт выдачи", "ожидает", "отделении связи", "pickup")):
        return "ready_for_pickup"
    if any(k in text for k in ("out for delivery", "передано курьеру", "передано в доставку")):
        return "out_for_delivery"
    if any(k in text for k in ("customs", "тамож")):
        return "customs"
    if any(k in text for k in ("arrived at destination country", "прибыло в страну назначения", "russia", "рф")):
        return "arrived_ru"
    if any(k in text for k in ("exception", "failed", "returned", "возврат", "неудач")):
        return "exception"
    if any(k in text for k in ("departed", "accepted", "отправ", "принято")):
        return "shipped"
    return "in_transit"


def fetch_cainiao_detail(track: str, timeout: float = 10.0) -> dict[str, Any]:
    """Read-only lookup on Cainiao Global public tracking JSON endpoint."""
    sanitize_no_proxy_env()
    url = (
        "https://global.cainiao.com/global/detail.json?mailNos="
        + urllib.parse.quote(track.strip(), safe="")
        + "&lang=ru-RU"
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/135.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        return {"ok": False, "error": f"HTTP {exc.code}", "track": track}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "track": track}

    modules = payload.get("module") if isinstance(payload, dict) else None
    if not isinstance(modules, list) or not modules:
        return {"ok": False, "error": "empty_module", "track": track}

    entry = modules[0]
    latest = entry.get("latestTrace") or {}
    desc = str(latest.get("desc") or "").strip()
    standerd = str(latest.get("standerdDesc") or "").strip()
    status_str = str(entry.get("status") or "").strip()
    detail_text = desc or standerd or status_str
    milestone = map_cainiao_milestone(detail_text, status_str) if detail_text else "in_transit"
    return {
        "ok": True,
        "track": track,
        "carrier": "cainiao",
        "milestone": milestone,
        "detail": detail_text,
        "event_time": latest.get("timeStr") or "",
        "raw_status": status_str,
    }


def apply_parcel_update(
    parcel: dict[str, Any],
    new_status: str,
    detail: str | None = None,
    storage_until: str | None = None,
) -> dict[str, Any]:
    if new_status not in MILESTONE_ORDER:
        raise ValueError(f"unknown status: {new_status}")
    prev = parcel.get("status", "created")
    changed = new_status != prev
    parcel["status"] = new_status
    if detail is not None:
        parcel["last_detail"] = detail
    if storage_until is not None:
        parcel["storage_until"] = storage_until
    parcel["updated_at"] = utc_now_iso()

    urgent_storage = False
    if parcel.get("storage_until"):
        try:
            deadline = date.fromisoformat(parcel["storage_until"])
            days_left = (deadline - date.today()).days
            if days_left <= 3:
                urgent_storage = True
        except ValueError:
            pass

    notify = (changed and new_status in NOTIFY_MILESTONES) or (
        urgent_storage and parcel.get("last_storage_alert") != date.today().isoformat()
    )
    if urgent_storage and notify:
        parcel["last_storage_alert"] = date.today().isoformat()

    return {
        "track": parcel["track"],
        "previous_status": prev,
        "status": new_status,
        "changed": changed,
        "notify": notify,
        "urgent_storage": urgent_storage,
    }


def build_anonymized_status(ledger: dict[str, Any]) -> dict[str, Any]:
    """Emit strictly anonymized counts for external dashboards (Zero-Leak)."""
    parcels = ledger.get("parcels", [])
    watchlist = ledger.get("watchlist", [])
    ready = sum(1 for p in parcels if p.get("status") == "ready_for_pickup")
    exceptions = sum(1 for p in parcels if p.get("status") == "exception")
    price_alerts = sum(1 for w in watchlist if w.get("alert_active"))
    has_updates = (ready + exceptions + price_alerts) > 0
    return {
        "status": "updates" if has_updates else "idle",
        "active_parcels": len(parcels),
        "ready_for_pickup": ready,
        "parcel_exceptions": exceptions,
        "watchlist_count": len(watchlist),
        "price_alerts": price_alerts,
        "updated_at": utc_now_iso(),
    }


def short_id(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8]


def emit(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ru_shopping", description="Read-only RU shopping & parcel tracker CLI")
    parser.add_argument(
        "--ledger",
        default=os.environ.get("RU_SHOPPING_LEDGER", str(DEFAULT_LEDGER)),
        help="Path to private ledger.json (default: ~/.local/share/ru-shopping/ledger.json)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_route = sub.add_parser("route", help="Show verified transport routing for a category")
    p_route.add_argument("category", choices=[*ROUTING_TABLE.keys(), "all"])

    p_up = sub.add_parser("unit-price", help="Compute normalized unit price")
    p_up.add_argument("price", type=float)
    p_up.add_argument("quantity_text")
    p_up.add_argument("--card-price", type=float, default=None)

    p_cmp = sub.add_parser("compare", help="Rank JSON offers from stdin or --file by fair unit price")
    p_cmp.add_argument("--file", default=None)
    p_cmp.add_argument("--by-card", action="store_true")

    p_cs = sub.add_parser("cache-set", help="Store a short-lived scout cache entry")
    p_cs.add_argument("key")
    p_cs.add_argument("payload_json")
    p_cs.add_argument("--ttl", type=int, default=DEFAULT_CACHE_TTL)

    p_cg = sub.add_parser("cache-get", help="Read a non-expired cache entry")
    p_cg.add_argument("key")

    p_wa = sub.add_parser("watch-add", help="Add a product URL to the price watchlist")
    p_wa.add_argument("--title", required=True)
    p_wa.add_argument("--url", required=True)
    p_wa.add_argument("--store", required=True)
    p_wa.add_argument("--target-price", type=float, required=True)
    p_wa.add_argument("--current-price", type=float, default=None)

    p_wr = sub.add_parser("watch-record", help="Record an observed price for a watched item")
    p_wr.add_argument("--id", required=True)
    p_wr.add_argument("--price", type=float, required=True)
    p_wr.add_argument("--card-price", type=float, default=None)

    sub.add_parser("watch-list", help="List watched products")
    p_wrm = sub.add_parser("watch-remove", help="Remove a watched product by ID")
    p_wrm.add_argument("--id", required=True)

    p_pa = sub.add_parser("parcel-add", help="Add an active parcel to track")
    p_pa.add_argument("--track", required=True)
    p_pa.add_argument("--title", required=True)
    p_pa.add_argument("--store", default="")
    p_pa.add_argument(
        "--carrier",
        default="auto",
        choices=["auto", "cainiao", "russian_post", "5post", "yandex", "cdek", "other"],
    )
    p_pa.add_argument("--price", type=float, default=None)
    p_pa.add_argument("--ordered-at", default=date.today().isoformat())

    p_pu = sub.add_parser("parcel-update", help="Update a parcel milestone (Quiet-by-Default)")
    p_pu.add_argument("--track", required=True)
    p_pu.add_argument("--status", required=True, choices=list(MILESTONE_ORDER.keys()))
    p_pu.add_argument("--detail", default=None)
    p_pu.add_argument("--storage-until", default=None)

    p_pt = sub.add_parser("parcel-track", help="Check public tracking status for one or all active parcels")
    p_pt.add_argument("--track", default=None)
    p_pt.add_argument("--all", action="store_true")

    p_pc = sub.add_parser("parcel-complete", help="Archive a delivered parcel into purchase history")
    p_pc.add_argument("--track", required=True)
    p_pc.add_argument("--delivered-at", default=date.today().isoformat())

    sub.add_parser("parcel-list", help="List active parcels")

    p_hs = sub.add_parser("history-search", help="Search archived purchase history")
    p_hs.add_argument("query", nargs="?", default="")

    sub.add_parser("status-summary", help="Emit anonymized Zero-Leak status JSON")

    args = parser.parse_args(argv)
    ledger_path = Path(args.ledger).expanduser()

    if args.cmd == "route":
        emit(ROUTING_TABLE if args.category == "all" else {args.category: ROUTING_TABLE[args.category]})
        return 0

    if args.cmd == "unit-price":
        emit(compute_unit_price(args.price, args.quantity_text, args.card_price))
        return 0

    if args.cmd == "compare":
        raw_text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
        offers = json.loads(raw_text)
        emit(compare_offers(offers, by_card=args.by_card))
        return 0

    ledger = load_ledger(ledger_path)

    if args.cmd == "cache-set":
        now_ts = int(time.time())
        ledger["cache"] = {
            k: v for k, v in ledger.get("cache", {}).items() if v.get("expires_at", 0) > now_ts
        }
        ledger["cache"][args.key] = {
            "expires_at": now_ts + max(60, args.ttl),
            "saved_at": utc_now_iso(),
            "payload": json.loads(args.payload_json),
        }
        save_ledger(ledger_path, ledger)
        emit({"ok": True, "key": args.key, "ttl": args.ttl})
        return 0

    if args.cmd == "cache-get":
        entry = ledger.get("cache", {}).get(args.key)
        if not entry or entry.get("expires_at", 0) <= int(time.time()):
            emit({"hit": False, "key": args.key})
            return 0
        emit({"hit": True, "key": args.key, "saved_at": entry["saved_at"], "payload": entry["payload"]})
        return 0

    if args.cmd == "watch-add":
        wid = short_id(f"{args.url}|{args.title}")
        item = {
            "id": wid,
            "title": args.title,
            "url": args.url,
            "store": args.store,
            "target_price": round(args.target_price, 2),
            "last_price": round(args.current_price, 2) if args.current_price else None,
            "last_alert_price": None,
            "alert_active": False,
            "added_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
        }
        ledger["watchlist"] = [w for w in ledger["watchlist"] if w["id"] != wid] + [item]
        save_ledger(ledger_path, ledger)
        emit(item)
        return 0

    if args.cmd == "watch-record":
        match = next((w for w in ledger["watchlist"] if w["id"] == args.id), None)
        if not match:
            emit({"ok": False, "error": "watch_id_not_found"})
            return 1
        effective = args.card_price if (args.card_price and args.card_price < args.price) else args.price
        prev_alert = match.get("last_alert_price")
        below_target = effective <= float(match["target_price"])
        should_notify = below_target and (prev_alert is None or effective < float(prev_alert) * 0.98)
        match["last_price"] = round(args.price, 2)
        if args.card_price is not None:
            match["last_card_price"] = round(args.card_price, 2)
        match["alert_active"] = below_target
        if should_notify:
            match["last_alert_price"] = round(effective, 2)
        match["updated_at"] = utc_now_iso()
        save_ledger(ledger_path, ledger)
        emit({"ok": True, "id": args.id, "notify": should_notify, "below_target": below_target, "item": match})
        return 0

    if args.cmd == "watch-list":
        emit(ledger["watchlist"])
        return 0

    if args.cmd == "watch-remove":
        before = len(ledger["watchlist"])
        ledger["watchlist"] = [w for w in ledger["watchlist"] if w["id"] != args.id]
        save_ledger(ledger_path, ledger)
        emit({"ok": True, "removed": before - len(ledger["watchlist"])})
        return 0

    if args.cmd == "parcel-add":
        track = args.track.strip().upper()
        carrier = detect_carrier(track) if args.carrier == "auto" else args.carrier
        parcel = {
            "track": track,
            "title": args.title,
            "store": args.store,
            "carrier": carrier,
            "price": round(args.price, 2) if args.price is not None else None,
            "ordered_at": args.ordered_at,
            "status": "created",
            "last_detail": "",
            "storage_until": None,
            "tracking_urls": tracking_urls(track, carrier),
            "updated_at": utc_now_iso(),
        }
        ledger["parcels"] = [p for p in ledger["parcels"] if p["track"] != track] + [parcel]
        save_ledger(ledger_path, ledger)
        emit(parcel)
        return 0

    if args.cmd == "parcel-update":
        track = args.track.strip().upper()
        parcel = next((p for p in ledger["parcels"] if p["track"] == track), None)
        if not parcel:
            emit({"ok": False, "error": "parcel_not_found"})
            return 1
        res = apply_parcel_update(parcel, args.status, args.detail, args.storage_until)
        save_ledger(ledger_path, ledger)
        emit({"ok": True, **res})
        return 0

    if args.cmd == "parcel-track":
        targets = (
            ledger["parcels"]
            if args.all
            else [p for p in ledger["parcels"] if p["track"] == (args.track or "").strip().upper()]
        )
        results: list[dict[str, Any]] = []
        dirty = False
        for parcel in targets:
            if parcel["carrier"] == "cainiao":
                fetched = fetch_cainiao_detail(parcel["track"])
                if fetched.get("ok"):
                    upd = apply_parcel_update(parcel, fetched["milestone"], fetched["detail"])
                    dirty = True
                    results.append({**fetched, **upd})
                else:
                    results.append({**fetched, "fallback_urls": parcel.get("tracking_urls", [])})
            else:
                results.append(
                    {
                        "ok": True,
                        "mode": "url_reference",
                        "track": parcel["track"],
                        "carrier": parcel["carrier"],
                        "status": parcel["status"],
                        "tracking_urls": parcel.get("tracking_urls", tracking_urls(parcel["track"], parcel["carrier"])),
                    }
                )
        if dirty:
            save_ledger(ledger_path, ledger)
        emit(results)
        return 0

    if args.cmd == "parcel-complete":
        track = args.track.strip().upper()
        parcel = next((p for p in ledger["parcels"] if p["track"] == track), None)
        if not parcel:
            emit({"ok": False, "error": "parcel_not_found"})
            return 1
        transit_days: int | None = None
        try:
            start = date.fromisoformat(parcel.get("ordered_at", ""))
            end = date.fromisoformat(args.delivered_at)
            transit_days = max(0, (end - start).days)
        except ValueError:
            pass
        archived = {
            "title": parcel["title"],
            "store": parcel.get("store", ""),
            "carrier": parcel.get("carrier", ""),
            "price": parcel.get("price"),
            "ordered_at": parcel.get("ordered_at"),
            "delivered_at": args.delivered_at,
            "transit_days": transit_days,
        }
        ledger["history"].append(archived)
        ledger["parcels"] = [p for p in ledger["parcels"] if p["track"] != track]
        save_ledger(ledger_path, ledger)
        emit({"ok": True, "archived": archived})
        return 0

    if args.cmd == "parcel-list":
        emit(ledger["parcels"])
        return 0

    if args.cmd == "history-search":
        q = args.query.strip().lower()
        items = ledger.get("history", [])
        matched = [h for h in items if not q or q in str(h.get("title", "")).lower() or q in str(h.get("store", "")).lower()]
        emit(matched)
        return 0

    if args.cmd == "status-summary":
        emit(build_anonymized_status(ledger))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
