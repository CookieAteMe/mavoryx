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
