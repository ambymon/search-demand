# RUNS: log of live runs (example)

A run log gets one line per paid run, so that before the next run you can see whether rates,
limits and API behaviour are still what the code assumes; a dated comment in the code cannot
tell you that. `python3 -m sdm.cli verify` looks here for a line with the run's date. Copy
this file to `RUNS.md` and keep your own log there. The rows below are illustrative: they
follow the shape of the author's own run log, with the names of studies replaced by neutral
descriptions, dates removed and amounts rounded. (The language of one study is still visible,
because its homonym stop-list ships with the tool.) In a real log the first column is the run date (`YYYY-MM-DD`), which is what
`verify` matches.

| Run | What was asked | Volume | Cost | What broke or what was learned |
|---|---|---|---|---|
| 1 | Smoke test: `search_volume` for a handful of queries in one non-English market | under 10 keywords | about USD 0.09 | A missing `search_volume` is not zero: a query with a documented live pain came back `null` (below the Ads threshold). `monthly_searches` had 11 months, not 12, so the measurement window is read from the data, never assumed. |
| 2 | Main path smoke: `expand` with 1 seed, then `measure --keywords-file` | about 1,000 keywords in 2 chunks | about USD 0.50 | `related_keywords` had never worked: the request sent `keywords` (plural) where the endpoint expects `keyword`, and the API answered top-level `20000 Ok` with a failed task inside, `result: null`, cost 0. The client now checks the status of every task, not only the top-level one. |
| 3 | Phase B of a study in a non-English market: wording from community research, then `expand` and `measure` | a few thousand queries, under a third on topic after filtering | about USD 1 | A homonym in the market's language (the same word also means a university midterm exam) added tens of thousands of searches of false volume, and one seed drifted into unrelated public services: more than half of the pool was off topic. This led to the relevance filter and to the homonym stop-list for that language (`sdm/data/stopwords-tr.json`). |
| 4 | `measure --phase b` across several countries, about 15 terms per market in the local language | under 100 terms | under USD 1 | Most of the countries were missing from the location cache and had to be added; `search_intent` rejected one language code with `40501 Invalid Field` after the volume had already been saved; in one language, queries with a year in them returned 0, so measure without the year. |
| 5 | First production `ads-batch`: image and video creatives for 1,000 advertiser domains (2 requests per domain), then Google Shopping images for 600 of them (1 request each) | 2,600 requests | about USD 6.50 | A small probe (40 requests, about USD 0.10) matched the balance change, so a probe is a reliable cost estimate. An empty result (`40102`) is still billed; about USD 0.0025 per request and about 30 requests a minute on 6 workers. `--target` returns every advertiser on a domain, affiliates and agencies included. One request per format avoids the result-depth cap that a mixed request hits. |
