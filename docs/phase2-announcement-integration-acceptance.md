# Phase 2 and announcement isolated integration acceptance

## Fixed inputs

The product tree follows `c3ce7780173e56ace4139269c698ef95daa2936a` to `f7696da3e862c947e626db3fa3df0b896fa45149`, `f6dc47c20bb883c5e9eeff9d0c4ba5699329b11e`, then `c921baea9456728025c6ec160d9e66e3f4e8f36d`. The independent acceptance source tree is `8d2f514bea0bd0695192ce188e493cf47fa72856`. Acceptance files are overlaid onto a clean archive of the announcement candidate. This is an isolated file-tree composition, not a Git merge or cherry-pick. The later P0 funding implementation and its acceptance files are excluded because explicit public schedule delivery remains blocked.

The base, Phase 2, announcement-normalization, and event-time commits have linear parent links. Their changed paths overlap in `docs/11-phase2-readonly-research-agent.md`, `research/README.md`, `research/agent.py`, and announcement implementation/tests. The sequential parent chain applies in order without a merge conflict. `uv.lock` has the same blob `7ce82c88e325e35638b75bc20692760b9d237df8` at all four fixed product commits and at `8d2f514`.

## Acceptance result

Run `uv run --locked --offline python -B scripts/accept_phase2_announcement_integration.py` to regenerate `acceptance-evidence/phase2-announcement/summary.json` and per-command output files. The matrix runs focused Phase 2 and announcement tests, the full offline regression suite, and three offline demos. Fixtures are synthetic and use fixed Mock behavior. Product-adapter tests call `research.agent.recommend` and `research.announcements.semantic_evidence` for available evidence, UTC event-time normalization, null reasons, availability/first-seen visibility, future plans, later observations and revisions, read-only behavior, `may_trade=false`, no order API, duplicate notices, asset association and technical-baseline reproducibility.

The strict xfail `research.test_public_notice_acceptance.test_pending_product_adapter_contract` fails to import `recommend_public_notices` from `research.agent`. The module exports `recommend`; `semantic_evidence` lives in `research.announcements`. Product-adapter tests invoke those current interfaces and pass. The xfail is an unimplemented legacy alias contract and does not indicate failure of the current tested interfaces. Public-notice version/conflict/threshold behavior remains a fixture contract and is not claimed as product integration.

The announcement parser supports a uniquely matched ISO-8601 timestamp with an explicit numeric timezone in the title. Natural-language dates, timezone abbreviations, timestamps without seconds, ranges and body parsing are outside the tested contract. All notice material is synthetic. No model quality, real announcement semantics, real accounts, trading, paid service or frozen holdout data was tested.

## Local pre-push review checklist

| Check | State | Evidence |
| --- | --- | --- |
| Fixed candidate and parent chain | Verified | SHA and parent metadata in `summary.json` |
| Isolated worktree and clean source branches | Verified | candidate archive and independent test overlay |
| Product and acceptance path overlap reviewed | Verified | fixed diff path review, documented above |
| Lockfile unchanged across fixed inputs | Verified | same `uv.lock` blob listed above |
| Focused offline tests | Verified | `summary.json` and focused output |
| Full offline regression | Verified | `summary.json` and full output |
| Three demos | Verified | each demo output file |
| Strict legacy-alias xfail cause | Verified | xfail output plus import path in source |
| P0 dynamic schedule integration | Not included | separate unresolved product adapter requirement |
| External push authorization / remote review | Not performed | this branch remains local |
| Real announcement semantics and live model quality | Not verified | synthetic fixtures only |

## Candidate topology and retest triggers

The local integration branch starts at the announcement candidate, then adds acceptance files and this report. The conceptual product sequence is baseline → Phase 2 → announcement normalization → announcement event-time → independent test overlay. No P0 branch is included. Re-run this matrix when any fixed Phase 2, announcement, or acceptance-source SHA changes, or when `recommend`, `semantic_evidence`, timestamp parsing, version visibility, evidence identity, model context, or read-only boundaries change. Replace the xfail only after a public-notice adapter contract ships.

## Funding history contract preparation

A separate fixture-only suite lives in `research/funding_history_contract_fixtures.py`. Run it independently with `uv run --locked --offline pytest -p no:cacheprovider -q research/funding_history_contract_fixtures.py`. It is not included in the Phase 2/announcement matrix counts above, and it does not exercise a shipped funding adapter.

Binance's USDⓈ-M developer documentation for `GET /fapi/v1/fundingRate` specifies inclusive `startTime` and `endTime` bounds, ascending `fundingTime` results, a default limit of 100, a maximum of 1000, and the latest 200 records when both time bounds are omitted. The funding-info endpoint supplies `fundingIntervalHours` for symbols with an adjustment. An unlisted symbol has no explicit interval in that response. The endpoint description does not define the omitted-symbol interval value, so the fixture leaves it unknown instead of applying a guessed eight-hour default. The documentation does not state that pagination proves the upstream history contains every settlement, and it does not state a settlement-history publication or cache SLA. The fixture distinguishes client-window completion from source-history completeness. A complete page walk never becomes proof of complete source history.

The fixture cases cover inclusive window edges, ascending rows, page limits, required continuation after a full page, overlap de-duplication, conflicting duplicate identities, regular and special rows at one timestamp, symbol mismatch, intermediate gaps, late rows found by retry, restartable cursor state, and idempotent replay. A full page requires a follow-up request, and a short or empty final page only closes the client's requested page walk. The docs do not define a source-completeness certificate, historical completeness guarantee, or arrival-delay/cache bound. Missing or malformed fundingInfo, unlisted symbols, empty pages, timeouts, failed requests, missing effective-time history, and missing actual settlement rows remain unknown or incomplete. Historical schedules require effective-time evidence plus actual settlement timestamps. A present-day `fundingIntervalHours` value cannot establish an older interval timeline. Because funding history responses can distinguish `REGULAR` and `SPECIAL` `rateType`, a same-timestamp row identity must retain that type rather than deduplicating solely by timestamp. If a bounded page is full, the next request advances past its last settlement timestamp. A later retry must overlap a known historical interval to discover a delayed row that arrives behind the persisted cursor.

The coordinator supplied the BANUSDT four-to-two-hour example effective 2025-02-24 08:00 UTC, a CYBERUSDT four-to-two-hour example, and a selected-contract one-to-four-hour change starting 2026-01-02 after 16 qualifying consecutive cycles. The related official announcement URLs were not captured or independently verified in this worker run. These details are therefore labeled coordinator-supplied and are not cited as independently verified announcement evidence. The 08:00 example is hour-aligned. The separate 08:37 transition in the fixtures is synthetic and demonstrates only that an implementation must accept explicit non-hour-aligned effective boundaries when such evidence exists. The fixtures do not claim that a specific Binance symbol used an off-hour effective time.

The endpoint contracts were checked against Binance's official developer market-data page on 2026-12-31. It documents `GET /fapi/v1/fundingRate`, inclusive time parameters, limit and ordering behavior, response `fundingTime` and `rateType`, and describes `GET /fapi/v1/fundingInfo` as returning symbols with adjusted funding cap/floor or interval. It says symbols without adjustments are not returned. The independently checked official developer reference was the [USDⓈ-M Market Data REST API](https://developers.binance.info/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data). The coordinator-supplied announcement examples remain unverified until their official announcement URLs are recorded.

The suite result is reported separately from the fixed candidate matrix. It is contract-fixture evidence only. The historical API docs describe `symbol`, `incomeType`-like result metadata and `rateType`, but do not promise that all upstream rows for a symbol and time range will be immediately visible; failures, timeouts, late rows or conflicting duplicate identities keep the assessment incomplete. Production completeness still requires the fixed adapter to page a bounded interval, persist/recover its cursor, reconcile delayed rows idempotently, and obtain historical effective interval boundaries or otherwise leave the schedule incomplete.

The separated funding-history fixture run completed **19 passed** with `uv run --locked --offline pytest -p no:cacheprovider -q research/funding_history_contract_fixtures.py`. Its captured console output and machine-readable status are recorded outside the Phase 2 matrix under `acceptance-evidence/funding-history-contract.txt` and `acceptance-evidence/funding-history-contract-summary.json`.
