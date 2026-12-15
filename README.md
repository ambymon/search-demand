<div align="center">

# search-demand

**Search demand and competitors' ads, measured before the money is spent.**

![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/Runtime%20deps-none-2EA043?style=flat-square)
![Tests](https://img.shields.io/badge/Tests-offline-2EA043?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-blue?style=flat-square)

[What you get](#what-you-get) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Architecture](#architecture-and-entrypoint-map) · [Commands](#commands) · [Limits](#limits)

</div>

A command-line tool for the research a marketer does before spending money. It answers two
questions with numbers:

- **What do people search for?** Seed phrases are expanded into the real long tail of Google
  queries, measured for monthly volume from Google Ads, labelled with search intent, grouped
  into pain themes and checked against Google Trends (all through the DataForSEO API).
- **Who already buys ads in this space?** Google Ads Transparency shows which advertisers run
  ads, in which formats and how long each creative has run; a vision model can read what the
  ads say; SpyFu adds the keywords a domain pays for.

Paid requests are priced from measured rates before they are sent, and a run stops before it
would cross its budget ceiling (two exceptions are listed under [Limits](#limits)). Raw API
responses are saved to disk before any processing, so every number in a report can be traced
back to the response it came from.

## What you get

An invented example on a neutral topic (working at a desk at home, US, English). All names and
numbers are made up; the columns are the tool's real output, abridged.

**Pain themes** — `measure --themes examples/themes-example.json`, the `themes` list of its
`--json` output (the printed table has the same columns; the `glued` count is omitted):

| theme | volume | queries | below_threshold | intent (intent_share) |
|---|---:|---:|---:|---|
| BACK AND NECK PAIN | 31600 | 412 | 96 | informational (71%) |
| SITTING TOO LONG | 22300 | 268 | 41 | commercial (58%) |
| PRICE | 12400 | 155 | 22 | transactional (64%) |
| WRIST AND HAND PAIN | 8100 | 187 | 63 | informational (82%) |
| SETUP AND SPACE | 5200 | 121 | 30 | commercial (49%) |
| *other (no theme matched)* | 3400 | 97 | 35 | informational (55%) |

The relevance filter kept 1240 of the 1415 non-brand queries; 35 queries that name a brand went
to a separate brand basket. `below_threshold` counts queries too small for Google Ads to report:
they stay in the theme, flagged, not counted as zero. The "other" label is printed in Ukrainian.

What this table supports: which pain to lead with, and through which channel. Back and neck pain
carries the most volume (38% of the measured total) but is mostly informational, a case for
content; sitting too long and price are commercial and transactional, which suggests testing ads.

<details>
<summary><b>Trend against an anchor: example output</b></summary>
<br />

`trend --anchor "standing desk" --with-volume --json`, its `rows`
(bid range omitted, `index` rounded to two decimals):

| keyword | volume | est_volume | index | cpc | peak_month |
|---|---:|---:|---:|---:|---|
| standing desk | 9900 | 9900 | 1.00 | 1.85 | 2026-01 |
| under desk treadmill | 4400 | 4158 | 0.42 | 1.10 | 2026-01 |
| standing desk mat | 880 | 792 | 0.08 | 0.95 | 2025-09 |

</details>

<details>
<summary><b>Advertisers: example output</b></summary>
<br />

`ads-batch --formats image,video`, columns of `ads-batch.csv` in their real
order, `;`-delimited in the file (first and last dates, 30-day activity and monthly counts per
format omitted):

| domain | image_ads | image_capped | image_long_90d | video_ads | video_long_90d | first_any | advertisers |
|---|---:|---:|---:|---:|---:|---|---|
| brand-a.example | 74 | 0 | 31 | 12 | 5 | 2023-04-11 | Brand A Inc. |
| brand-b.example | 120 | 1 | 18 | 0 | 0 | 2025-02-03 | Brand B LLC |
| brand-c.example | 9 | 0 | 0 | 3 | 1 | 2025-10-20 | Brand B LLC \| Brand C |

`image_capped = 1`: the domain's creatives reached `--depth` (120 by default); Transparency
returns the newest first, so its `first_any` can be later than the real start. The table is
per domain, not per pain: Brand A has kept 31 image creatives running 90 days or more, a sign
(not proof) that ads in this space pay back.

</details>

## Why a tool and not a one-off script

| | One-off script over the same API | search-demand |
| --- | --- | --- |
| **Cost of a run** | Known when the invoice arrives | **Priced before the request** from measured rates; the run stops before its ceiling ([`sdm/budget.py`](sdm/budget.py); two exceptions under [Limits](#limits)) |
| **Crash in post-processing** | The API call is paid for again | **Raw responses are on disk first** with `--out` ([`sdm/rawio.py`](sdm/rawio.py)); `serp`, `ads-batch` and `ads --read` skip what is already saved |
| **Query too small for Google Ads to report** | Counted as zero demand | **Kept and flagged** as below the threshold ([`sdm/normalize.py`](sdm/normalize.py)) |
| **Off-topic queries from expansion** | Inflate the totals | **Relevance filter** with a report of what was dropped ([`sdm/relevance.py`](sdm/relevance.py)) |
| **Where a number came from** | The session that produced it | **Traceable to a saved response**; `verify` checks a run against 11 checkpoints ([`sdm/verify.py`](sdm/verify.py)) |

## Quick start

**Requirements:** Python 3.9 or newer, standard library only (no runtime dependencies);
`pytest` for the test suite.

```bash
git clone https://github.com/ambymon/search-demand.git
cd search-demand
python3 -m pytest -q          # offline, against recorded API responses
python3 -m sdm.cli --help
```

A price estimate for a run, before any account exists:

```console
$ python3 -m pytest -q | tail -1
221 passed in 0.65s
$ python3 -m sdm.cli cost --seeds 8 --pool 6000 --geo us --phase a --out /tmp/sdm-demo > /dev/null
$ cat /tmp/sdm-demo/raw/cost-estimate.json
{
  "geo": "us",
  "phase": "a",
  "seeds": 8,
  "pool": 6000,
  "cost": 2.868,
  "ceiling": 3.0
}
```

<sub>Real output, no account and no network needed: a phase A run with 8 seed phrases and a pool
of 6,000 queries is estimated at USD 2.87 against its USD 3 ceiling.</sub>

There is no package to install and no `sdm` entry point: run the module from the repository
root. Live runs need a DataForSEO account (see [Configuration](#configuration)). With it alone,
`doctor`, `expand`, `measure`, `suggest`, `trend`, `serp`, `advertisers`, `ads` and `ads-batch`
work; `cost` and `verify` need no account.

## How it works

```text
search demand     seed phrases -> cost (offline estimate) -> expand -> measure -> trend, verify
ad intelligence   queries -> serp (who ranks and who sells)
                  brand names -> advertisers
                  domains -> ads, ads-batch -> ads --read
paid requests     priced before they are sent (two exceptions under Limits);
                  with --out, the raw response is saved before any processing
```

A study runs in two phases. Phase A is a cheap, coarse filter over 5 to 15 seed phrases, run
before any qualitative research and capped at USD 3. Phase B ranks pains precisely after the
wording of real people has been collected (forums, reviews), capped at USD 40. `--phase a|b`
selects the ceiling for `cost`, `expand` and `measure`.

The budget gate (`sdm/budget.py`) prices each request from measured per-endpoint rates before
it is sent and stops the run when the next request would cross the ceiling. For `measure`,
`suggest`, `serp` and `ads-batch` the amount spent is accumulated in `<run dir>/raw/spend.json`,
so the ceiling holds across repeated calls into the same directory (`serp --ceiling` and
`ads-batch --budget` set it, defaults USD 40 and 15). An endpoint without a measured rate is
refused rather than guessed.

<details>
<summary><b>What <code>measure</code> does to a pool, step by step</b></summary>
<br />

In the order the code applies it (`cmd_measure` in `sdm/cli.py`):

1. **Volume in chunks** of up to 1,000 queries, with a budget check before each chunk. A query
   with no volume is below the Google Ads reporting threshold: it is kept and flagged, not zero.
2. **One language per pool.** A mixed pool is refused: its totals would belong to no market.
3. **Intent** from the live `search_intent` endpoint (`--no-intent` skips it,
   `--intent-min-volume N` buys it only for queries with at least N searches).
4. **Brand split** (`--brands`), done first: queries naming a brand go to a separate basket,
   because a brand query often lacks the niche's words and the relevance filter would drop it.
5. **Homonym stop-list** for the pool's language (`sdm/data/stopwords-<lang>.json`,
   `--no-stopwords` to skip). A word with another meaning in the language adds false volume: in
   one run, a word that also means a university exam added tens of thousands of searches.
6. **Relevance filter.** A query stays only if it matches a root of the seed phrases, which
   `expand` saves to `raw/expand.json` (or the patterns passed with `--relevance`). Expansion
   pulls the whole category, not the niche: in one run more than half of the pool was off topic.
   With no seeds and no `--relevance` the filter is off and the output says so. Kept and dropped
   counts and the dropped queries go to `raw/relevance-report.json`.
7. **Pain themes** from the map passed with `--themes`: each query goes to the first theme whose
   regular expression matches, the rest to "other". A theme gets volume, query count, count
   below the threshold and its most common intent with its share. Close variants that Keyword
   Planner reports with the same volume and monthly series are counted once.
8. **Measurement window**: first month, last month and number of months, read from the data.
   The API does not always return 12 months; one response had 11.
9. **Draft clusters** by the first significant word of each query (`--cluster`, on by default),
   labelled as draft in the output.

</details>

## Architecture and entrypoint map

| Component | Path | Role |
| --- | --- | --- |
| **CLI entrypoint** | [`sdm/cli.py`](sdm/cli.py) | All 12 commands; raw responses are written before any processing |
| **Budget gate** | [`sdm/budget.py`](sdm/budget.py) | Measured per-endpoint rates, run estimate, ceiling check |
| **API client** | [`sdm/client.py`](sdm/client.py) | DataForSEO over HTTP; credentials never printed or put in a URL |
| **Credentials** | [`sdm/config.py`](sdm/config.py) | Environment variables first, read at call time |
| **Expansion** | [`sdm/expand.py`](sdm/expand.py) | Seed phrases to a deduplicated pool, two endpoints |
| **Normalisation** | [`sdm/normalize.py`](sdm/normalize.py) | Flat rows; below-threshold volume is not zero |
| **Filters** | [`sdm/relevance.py`](sdm/relevance.py), [`sdm/stopwords.py`](sdm/stopwords.py) | Niche relevance filter, homonym stop-list per language |
| **Pain themes** | [`sdm/themes.py`](sdm/themes.py) | Theme map to volume, query count and dominant intent |
| **Trends** | [`sdm/trends.py`](sdm/trends.py) | Batches of five with a fixed anchor, one scale |
| **Ad intelligence** | [`sdm/ads.py`](sdm/ads.py), [`sdm/serp.py`](sdm/serp.py), [`sdm/vision.py`](sdm/vision.py), [`sdm/spyfu.py`](sdm/spyfu.py) | Ads Transparency, first page of results, creative reading, SpyFu |
| **Run checkpoints** | [`sdm/verify.py`](sdm/verify.py) | 7 hard and 4 soft checkpoints for a finished run |
| **Pool splits** | [`sdm/classify.py`](sdm/classify.py) | Brand basket, intent, one-language check, draft clusters |
| **Locations** | [`sdm/locations.py`](sdm/locations.py) | Country to location code; an unknown geo is an error, not a guess |
| **Raw storage** | [`sdm/rawio.py`](sdm/rawio.py) | Writes each raw response to the run directory before processing |
| **Tests** | [`tests/`](tests/) | `python3 -m pytest -q`: offline, recorded responses in [`tests/fixtures/`](tests/fixtures/) |
| **Example theme map** | [`examples/themes-example.json`](examples/themes-example.json) | Input format for `measure --themes` |

## Commands

<details>
<summary><b>Search demand: <code>doctor</code>, <code>cost</code>, <code>expand</code>, <code>measure</code>, <code>suggest</code>, <code>trend</code>, <code>verify</code></b></summary>
<br />

Every command that calls the API accepts `--out <run dir>`. Raw responses are saved to
`<run dir>/raw/*.json` before any processing, so a crash in post-processing never costs a
second API call. All of these need a DataForSEO account, except `cost` and `verify`.

| Command | What it does | Example |
|---|---|---|
| `doctor` | Checks credentials, prints the account balance and the rates `cost` uses (from `sdm/budget.py`); `--out` saves the account's live price tree | `python3 -m sdm.cli doctor` |
| `cost` | Estimates the price of a run before it starts, offline | `python3 -m sdm.cli cost --seeds 8 --pool 6000 --geo us --phase a` |
| `expand` | Seed phrases to a deduplicated pool of related queries; writes `expanded.txt` | `python3 -m sdm.cli expand --seeds "standing desk,back pain from sitting" --geo us --lang en --phase a --out runs/desk-us` |
| `measure` | Volume, intent, brand split, relevance filter, pain themes and measurement window for a pool (see [How it works](#how-it-works)) | `python3 -m sdm.cli measure --keywords-file runs/desk-us/expanded.txt --geo us --lang en --brands "brand a,brand b" --themes examples/themes-example.json --out runs/desk-us` |
| `suggest` | The tail of queries that contain a phrase, with volume already attached | `python3 -m sdm.cli suggest --cell "standing desk" --limit 500 --geo us --lang en --out runs/desk-us` |
| `trend` | Google Trends in batches of five: four terms plus one anchor term repeated in every batch, so all terms land on one scale; `--with-volume` adds Ads volume, CPC and the peak month | `python3 -m sdm.cli trend --keywords "under desk treadmill,standing desk mat" --anchor "standing desk" --geo us --lang en --with-volume` |
| `verify` | Checks a finished run directory against 11 checkpoints (7 hard ones from the raw files of the run directory, its git status and the run log; 4 soft ones from the `--artifact` file: corpus, second-signal, header and `phase-a:` stamps); exits 1 if a hard one fails | `python3 -m sdm.cli verify runs/desk-us --artifact report.md` |

`measure --from-suggest` reads the volumes that `suggest` already paid for instead of buying
them again. `python3 -m sdm.cli <command> --help` lists every flag.

</details>

<details>
<summary><b>Ad intelligence: <code>serp</code>, <code>advertisers</code>, <code>ads</code>, <code>ads-batch</code>, <code>spyfu</code></b></summary>
<br />

| Command | What it does | Needs | Example |
|---|---|---|---|
| `serp` | First page of Google results per query: organic domains (the real domain is recovered from the breadcrumb when Google returns a redirect link) and Shopping ads with seller and price; writes `serp.csv`; a query already saved with the same parameters is read from disk, not bought again | DataForSEO | `python3 -m sdm.cli serp --keywords "standing desk,under desk treadmill" --geo us --lang en --out runs/desk-serp` |
| `advertisers` | Finds Ads Transparency advertiser IDs by company or brand name (a domain finds nothing), with the approximate number of ads and the verified flag | DataForSEO | `python3 -m sdm.cli advertisers --query "Brand A" --geo us` |
| `ads` | Creatives of one advertiser, by `--advertiser-ids`, `--target <domain>` or `--brand <key>` (all domains of a brand from `sdm/data/advertisers.json`): count per format, first and last shown, active in the last 30 days, running 90 days or more, new creatives per month, the ten longest-running | DataForSEO | `python3 -m sdm.cli ads --target brand-a.example --geo us --out runs/desk-ads` |
| `ads --read N` | The same, plus a vision model reads the N longest-running creatives (see below) | DataForSEO + Gemini | `python3 -m sdm.cli ads --brand brand-a --read 5 --out runs/desk-ads` |
| `ads-batch` | `ads` for a list of domains, one request per domain and format, run in parallel; writes `ads-batch.csv` (one row per domain); resumes after an interruption | DataForSEO | `python3 -m sdm.cli ads-batch --targets-file domains.txt --formats image,video --geo us --budget 5 --out runs/desk-ads` |
| `spyfu` | SpyFu data for a domain: paid keywords with CPC and monthly cost (`paid`), ad history with the keywords each ad ran on (`history`), monthly budget and paid clicks (`overview`) or competitors on paid keywords (`rivals`) | `treg` CLI | `python3 -m sdm.cli spyfu paid --domain brand-a.example --rows 20 --country US` |

**Resuming `ads-batch`.** `--out` is required. Each domain and format is saved as its own raw
file; a format the domain does not run (API code `40102`) leaves an `-EMPTY` marker. A re-run
into the same directory skips every pair that has either file, so nothing is paid twice, and
retries the failed ones. Temporary errors (HTTP 402, 429, 5xx, timeouts) are retried three times
after 15, 30 and 45 s (`RETRIES`, `RETRY_WAIT` in `sdm/cli.py`). `--budget` (default USD 15)
caps the directory across restarts. The CSV is rebuilt from disk and lists only domains with
every format collected. Exit code 1 if the budget stopped the run or a request failed.

**Reading creatives.** Ads Transparency serves even text ads as images, so their wording is not
available as text. `ads --read N` takes the N longest-running creatives that have a preview
image, downloads each image and asks Gemini for JSON with `headline`, `description`, `offer`,
`price`, `product`, `angle` and `cta` (null when absent). With `--out`, each answer is saved as
`raw/vision-<creative_id>.json` and reused on a re-run; a creative that failed to download or
parse is saved with an `error` field and reused too, so delete its file to retry.

</details>

## Configuration

Credentials are read from environment variables at call time. They are never written to disk
or printed.

| Variable | Used by | Value |
|---|---|---|
| `DATAFORSEO_AUTH` | every DataForSEO command | base64 of `login:password`, sent as HTTP Basic auth |
| `GEMINI_API_KEY` | `ads --read N` only | a Gemini API key |
| `SDM_VISION_MODEL` | `ads --read N` only | optional: overrides the Gemini model set in `sdm/vision.py` |

```bash
export DATAFORSEO_AUTH="$(printf '%s' 'your_login:your_password' | base64)"
python3 -m sdm.cli doctor   # checks auth, prints balance and the rates in sdm/budget.py
```

If a credential variable is unset or empty, the tool falls back to reading the secret from a
Proton Pass vault through `pass-cli` (see `sdm/config.py`).

Two commands need something extra. `ads --read N` also needs a Gemini API key. `spyfu` does
not use DataForSEO at all: it shells out to the third-party `treg` CLI, which must be
installed and signed in with a token (`treg login --token <token>`).

## Limits

- Rates in `sdm/budget.py` were measured on a live account and are not refreshed automatically:
  `doctor --out <dir>` saves the account price tree for a manual comparison.
- Only the locations listed in `sdm/data/locations.json` resolve. An unknown geo is an error,
  not a guess. Some codes there were taken from the DataForSEO reference and not confirmed by a
  live call.
- Google Ads volume and Google Trends are one signal family, not two independent ones. `trend`
  gives a level against the anchor and a peak month, not a growth rate.
- There is no built-in theme map: pain themes for `measure` come only from a file passed with
  `--themes` (format: `examples/themes-example.json`).
- The homonym stop-list exists only for Turkish (`sdm/data/stopwords-tr.json`), and most test
  fixtures are recorded Turkish and US responses.
- `verify` expects a run log (`RUNS.md`) next to the `sdm` package and fails its run-log
  checkpoint without one. `RUNS.example.md` shows the format.
- The SERP data DataForSEO returns has no text-ads block, so `serp` cannot list who buys a
  keyword.
- Ads Transparency gives creatives, formats and dates, not spend, impressions, keywords or bids.
  How long a creative has run is a proxy for whether it pays back, not a measurement.
- The vision step sees one preview image per creative (for a video, a still frame). Its Gemini
  calls and `advertisers` lookups are paid but not counted by the budget gate.
- SpyFu figures are SpyFu's own model (volume × CTR × CPC), not Google data.
- **Language.** Code comments, docstrings and CLI messages are in Ukrainian. Identifiers,
  command names, flags, JSON keys and CSV columns are in English.

## Credits and license

The tool was written with AI coding agents (Claude Code). The architecture, the measurement
rules and the domain logic are the author's; the agents wrote code and tests to them.

Data comes from the DataForSEO API, Google Ads Transparency, Gemini (optional) and SpyFu through
the `treg` CLI (optional). These services are not part of the repository and need their own
accounts; the test fixtures are recorded responses. Licensed under the [MIT License](LICENSE).
