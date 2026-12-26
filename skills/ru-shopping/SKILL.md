---
name: ru-shopping
description: >-
  Unified read-only shopping scout and parcel tracker for Russian e-commerce and
  cross-border deliveries (Ozon, Wildberries, Yandex Market, AliExpress.ru, DNS,
  Citilink, M.Video, Apteka.ru, Cainiao Global, GdePosylka, 5Post, Gmail).
  Compares fair unit prices and card-vs-regular pricing, watches target prices,
  tracks parcels via verified foreign-egress-compatible channels, and keeps a
  private local purchase history without logging into store accounts or
  bypassing CAPTCHAs.
---

# ru-shopping

Unified, read-only shopping assistant and parcel tracker designed for AI agents
running in cloud sandboxes or local workspaces (Claude Code, OpenAI Dots,
Grok Bot, OpenClaw, Muse, and other Agent Skills runtimes).

## Core Safety & Honesty Rules

1. **Read-only guest access only.** Never log into Russian store accounts,
   banks, or government portals; never request, store, or reuse store cookies,
   SMS codes, phone numbers, home addresses, or payment cards.
2. **No CAPTCHA or access-control bypass.** Never solve, click through, or
   bypass interactive CAPTCHAs, proof-of-work gates, or `403`/`417` geo-blocks.
   If a store asks for interactive verification or blocks the request, stop for
   that store, mark it honestly as blocked/verification-required, and return
   results from the remaining accessible stores along with a direct link for the
   user.
3. **Zero-Leak local storage.** Keep personal ledger files (`ledger.json`)
   strictly private (`chmod 600`), outside git repositories, public workspaces,
   or shared web views. When updating an external status view (such as
   `room-state.json`), emit only anonymized counts/flags — never tracking
   numbers, store order IDs, addresses, or recipient names.
4. **Evidence before claims.** Never invent prices, stock availability, or
   delivery milestones. Clearly label unverified or region-dependent fields.

## When to Trigger

- **Scout (on demand):** User asks to find a product, compare prices across
  Russian stores, check unit cost (per 100 g / kg / capsule / piece / GB), or
  verify whether a discount is real.
- **Watchlist (on demand + optional daily quiet check):** User asks to monitor
  specific product URLs and alert only if price drops below a target threshold.
- **Parcel Tracking (on demand + optional quiet check):** User provides a
  tracking number or asks to check active orders via Gmail + verified tracking
  endpoints.
- **History / Repeat Order (on demand):** User asks what they paid previously,
  how long delivery took, or whether current prices beat their last purchase.

## Workflow

### 1. Price Scout (`scout`)

Read `references/access-matrix.md` before fetching so you use the lightest
transport that actually works from cloud egress:

- **Category routing (do not hit every store blindly):**
  - *Electronics / PC / Gadgets:* Yandex Market (HTTP), M.Video (HTTP), then
    Ozon, DNS, Citilink (real browser).
  - *Everyday goods / Supplements / Sports nutrition:* Yandex Market (HTTP),
    then Ozon, Wildberries, AliExpress.ru (real browser).
  - *Pharmacy / Health:* Apteka.ru (real browser), Yandex Market (HTTP), Ozon
    (real browser).
  - *Never attempt direct scraping on hard-blocked domains:* `pochta.ru`,
    `cdek.ru`, `lamoda.ru`, `myindia.ru`, `megamarket.ru`, `eda.yandex.ru`,
    `rzd.ru`, `ddxfitness.ru`.
- **Rate discipline & caching:**
  - Maximum 1–2 page fetches per store per user request.
  - Check the local 45-minute cache first (`ru_shopping.py cache-get`) so
    follow-up questions do not re-query stores.
- **Fair price normalization:**
  - Run `scripts/ru_shopping.py unit-price` whenever package weight, volume,
    count, or capacity differs across listings (e.g., `900 g` vs `1.2 kg`,
    `60 caps` vs `120 caps`).
  - Always distinguish **special-card price** (e.g., Ozon Card / WB Wallet)
    from the **regular price** when both are shown.
  - Flag obvious red flags: seller with very few reviews, cross-border shipping
    with long ETA or customs risk, non-local plug/warranty, inflated "before
    discount" anchor prices.
  - Note when pricing/stock depends on delivery region because the guest session
    has no saved city.
- **Output format:** compact comparison table (`Store | Product & Pack | Regular
  Price | Card Price | Unit Price | Delivery / Seller Notes | Link`) plus a
  1-line note on any skipped/blocked stores.

### 2. Price Watchlist (`watch`)

- Store 1–5 concrete product URLs and target prices via
  `scripts/ru_shopping.py watch-add`.
- During scheduled checks (at most once per day), inspect only tracked URLs via
  their mapped transport, record observed prices with `watch-record`, and
  **stay silent unless a price drops below target** (or a meaningful new
  discount crosses the threshold).

### 3. Parcel Tracking (`track`)

Use only verified cloud-accessible channels (see `references/access-matrix.md`
and `references/gmail-patterns.md`):

1. **Passive Gmail ingestion (when Gmail connector is available):**
   - Search read-only for shipping/pickup notifications from stores and carriers
     (Russian Post, Yandex Delivery, Ozon, cross-border stores such as
     MYINDIA).
   - Extract tracking number, carrier, milestone status, pickup point hint, and
     storage deadline if present.
2. **Direct public tracking (no login, no CAPTCHA bypass):**
   - Run `scripts/ru_shopping.py track --all` (queries `global.cainiao.com`
     JSON API for AliExpress/Cainiao numbers and provides clean tracking URLs
     for GdePosylka / 5Post when carrier APIs require web view).
3. **Quiet by Default notifications:**
   - Do not notify on routine "in transit" ticks.
   - Notify only on major milestone transitions:
     `shipped` -> `customs_or_arrived_ru` -> `out_for_delivery` ->
     `ready_for_pickup` (highlight storage deadline!), or `exception`.
   - When the user confirms delivery, archive the item via
     `scripts/ru_shopping.py parcel-complete` so it moves into purchase history.

### 4. Purchase History (`history`)

- On "repeat order" or "how much did I pay last time", query
  `scripts/ru_shopping.py history-search <query>` to surface previous price,
  unit price, store, and transit days, then compare against current scout
  results.

### 5. Optional Anonymized Status Summary

If the agent maintains a room/dashboard state file, run
`scripts/ru_shopping.py status-summary` to obtain a strictly anonymized JSON
payload containing only counts and flags (never tracking codes, order numbers,
store names with PII, or addresses).
