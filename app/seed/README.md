# Seed lists

| File | What it holds | Loaded by |
|---|---|---|
| `workday_seed.csv` | Workday career sites (`name,host,site,india_jobs_when_verified`) | `discover.load_seed()`, origin `seed` |
| `companies_seed.csv` | Extra Greenhouse, Lever, Ashby and SmartRecruiters boards (`ats,slug,name`) not in the open directory | `discover.load_seed()`, origin `seed` |
| `top_payers.csv` | Companies marked "Top payer" (`name,aliases`, aliases split by `|`) | default of the `top_payers` setting; aliases used when matching |

The top-payer list comes from general knowledge of the Indian tech market. It is **not pay data**,
so edit it freely under Settings, Jobs I want ("Companies I consider top payers").

Check every board before shipping a change:

```
python scripts/verify_seed.py        # exits non-zero if a row answers 404/410/422
```

On 2026-11-11 all 68 rows answered (0 dead).

## Applicant systems of companies not reachable by a guessed slug

Found with `python scripts/find_ats.py <careers-url>` on 2026-11-11, then confirmed with one real
API call per hit.

| Company | System found | Added? |
|---|---|---|
| Visa | Workday `visa.wd5.myworkdayjobs.com/Visa` (98 India results) | yes, `workday_seed.csv` |
| Mastercard | Workday `mastercard.wd1.myworkdayjobs.com/CorporateCareers` (229) | yes, `workday_seed.csv` |
| BrowserStack | Workday `browserstack.wd3.myworkdayjobs.com/External` (31) | yes, `workday_seed.csv` |
| Arcesium | Greenhouse `arcesiumllc` (38 jobs, 11 India) | yes, `companies_seed.csv` |
| Glean | Greenhouse `gleanwork` (124 jobs, 20 India; the page builds the link in script, slug found by API) | yes, `companies_seed.csv` |
| UiPath | Ashby `uipath` (98 jobs, 10 India) | yes, `companies_seed.csv` |
| Roche | Workday `roche.wd3.myworkdayjobs.com/roche-ext` (37 India jobs on 2027-01-02, listed per city) | yes, `workday_seed.csv` |
| Charles Schwab, Octave, Anaptyss | own sites (2027-01-02) | yes, `app/sources/employers.py` reads their sitemaps |
| T-Mobile | Workday for the US; India jobs are on Talent500 | no: see "Not automated" in `docs/reference.md` |
| Atlassian | iCIMS | no: system not supported |
| American Express | Eightfold (`aexp`) | no: Eightfold not built (fewer than 3 wanted companies use it) |
| Qualcomm | Eightfold | no: same |
| Oracle | Oracle Recruiting (`eeho.fa.us2.oraclecloud.com`) | no: system not supported |
| Jupiter | Keka | no: system not supported |
| Uber, PayPal, SAP Labs, Akamai, Cohesity, Nutanix, Hudson River Trading | page answers HTTP 403 to scripts | no: use "Add job by link" |
| Google, Microsoft, Apple, Meta, Intuit, Walmart Global Tech, Goldman Sachs, JPMorgan, Cisco, Flipkart, PhonePe, Swiggy, Zomato (Eternal), Zepto, Dream11, Postman, Chargebee, Juspay, Rippling, Harness, Tekion, ThoughtSpot, Moveworks, Confluent, D. E. Shaw, Quadeye, Graviton, Optiver, Media.net, Navi, Slice, Upstox, Deel | own portal, or the listing is built in the browser with no system host in the page | no: use "Add job by link". Many of these also appear through freehire.me, LinkedIn and Naukri |

Eightfold has 2 wanted companies here (American Express, Qualcomm). A new system is added once at
least 3 use it, so it was not built.
