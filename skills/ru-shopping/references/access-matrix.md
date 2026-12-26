# Empirical Access Matrix (Cloud Foreign Egress)

Observed read-only guest-access behavior from a cloud-edge foreign egress IP
(standard HTTP GET vs real Chromium browser, 1 request per host, strictly no
login and no interactive CAPTCHA solving).

> **Important caveat:** Passing a landing-page entry test does not guarantee
> unlimited pagination. Keep browser requests strictly capped at **1–2 pages per
> store per user request** and reuse the 45-minute local cache.

## Tier 1 — Fast HTTP (`200 OK`, no browser required)

| Service | Domain | Role | Notes |
| --- | --- | --- | --- |
| Yandex Market | `market.yandex.ru` | Price scout | Returns full HTML on guest HTTP; verify region/city display |
| M.Video | `mvideo.ru` | Electronics scout | Clean HTTP `200` |
| Yandex Lavka | `lavka.yandex.ru` | Groceries reference | Clean HTTP `200`, availability depends on address |
| Cainiao Global | `global.cainiao.com` | Cross-border tracking | Public JSON endpoint `global/detail.json` |
| GdePosylka | `gdeposylka.ru` | Multi-carrier tracking | Clean HTTP `200`; useful bridge for RU Post / CDEK tracks |
| 5Post | `fivepost.ru` | Pickup-point tracking | Clean HTTP `200` |
| Boxberry | `boxberry.ru` | Tracking / redirect | HTTP `200` (redirects to Yandex Delivery) |
| Aviasales | `aviasales.ru` | Travel reference | Clean HTTP `200` |
| Tutu | `tutu.ru` | Rail / travel reference | Clean HTTP `200` (practical alternative to blocked `rzd.ru`) |

## Tier 2 — Real Browser Required (Guest Entry Passes Auto-Check)

Naked HTTP hits WAF / `wbaas` / Qrator (`307`, `401`, `429`, `432`, `498`),
while a real Chromium guest session clears the initial browser check.

| Service | Domain | Bare HTTP Result | Browser Result | Usage Guidance |
| --- | --- | --- | --- | --- |
| Ozon | `ozon.ru` | `307` hang | Opens | Primary marketplace scout (1–2 requests, note Ozon Card vs regular price) |
| Wildberries | `wildberries.ru` | `498` (`wbaas`) | Opens after check | Direct `search.wb.ru` fails (`498`); use browser cautiously |
| AliExpress.ru | `aliexpress.ru` | JS check | Opens | Guest product lookup; track orders via Cainiao Global |
| DNS | `dns-shop.ru` | `401` Qrator | Opens | Electronics comparison |
| Citilink | `citilink.ru` | `429` Qrator | Opens | Electronics comparison |
| Apteka.ru | `apteka.ru` | `432` Qrator | Opens | Pharmacy / supplement price reference |
| Avito | `avito.ru` | `429` Qrator | Opens | Single-listing lookup only; high block risk on multi-page browsing |
| Cian | `cian.ru` | JS check | Opens | Single-listing lookup only |
| Kinopoisk | `kinopoisk.ru` | SSO redirect | Opens | Media reference |

## Tier 3 — Hard-Blocked or Unreliable From Cloud Egress (Do Not Scrape)

| Service | Domain | Observed Failure | Recommended Alternative |
| --- | --- | --- | --- |
| Russian Post | `pochta.ru` | `417` VPN/geo error | Gmail delivery emails + GdePosylka |
| CDEK | `cdek.ru` | `403 Forbidden` | Gmail emails + GdePosylka |
| Lamoda | `lamoda.ru` | `403` Request rejected | Skip and report honestly |
| MYINDIA | `myindia.ru` | Empty `200` (274 B) / timeout | Gmail order emails (`order@myindia.ru`) |
| Russian Railways | `rzd.ru` | Timeout / DNS error | Use `tutu.ru` |
| DDX Fitness | `ddxfitness.ru` | `403` Qrator | Skip |
| Yandex Eda | `eda.yandex.ru` | Interactive CAPTCHA | Skip (do not bypass) |
| Megamarket | `megamarket.ru` | Interactive CAPTCHA | Skip (do not bypass) |
| 2GIS | `2gis.ru` | Infinite spinner | Skip |

## Never Connect (Hard Security Boundary)

- Russian banks (Sber, T-Bank, VTB, Alfa, etc.)
- Government portals (Gosuslugi, FNS, mos.ru)
- Authenticated marketplace accounts (SMS `+7` login, saved cards, personal addresses)
