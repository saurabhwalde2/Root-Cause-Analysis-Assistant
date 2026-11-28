# TASK.md

Current phase: **D1 Foundations** · Status: in progress · Last updated: 2026-11-28

## D1: Foundations

- [ ] D1.1 Verify facts. **Owner action:** create the Gemini key in AI Studio (restricted to the Generative Language API), put it in `.env`, record RPM/RPD for the three models, confirm no billing account is linked. Then run `scripts/smoke_gemini.py`.
- [x] D1.2 Docs v1: README, REQUIREMENTS, ARCHITECTURE, DESIGN, RULES, AGENTS, CLAUDE, TASK, DATA_DICTIONARY; outlines of SECURITY, TEST_PLAN, EVALUATION, ANALYTICS
- [ ] D1.3 uv project, Ruff, pytest, config, taxonomy, contracts, fakes
- [ ] D1.4 Compose db service, init SQL, roles, grants, pools, role tests
- [ ] D1.5 Synthetic data generator (small, then medium), manifest, determinism test
- [ ] D1.6 Masking + loader (`rca-seed`)
- [ ] D1.7 Verify counts and leakage; update docs

### D1.1 research checklist

| Question | Owner | Answer | Source |
|---|---|---|---|
| Stable Flash-Lite / Flash IDs available to this project | owner | | AI Studio |
| RPM / RPD per model | owner | | AI Studio rate-limit page |
| Billing account linked? (must be none) | owner | | Cloud console |
| Tools + response_schema in one call on Flash-Lite | smoke script | | `scripts/smoke_gemini.py` |
| Which Pydantic features `response_schema` accepts | Claude | | SDK docs + installed source |
| `thinking_level`, usage field names, error types in google-genai | Claude | | installed SDK |
| FastEmbed cache env var / `cache_dir`, `query_embed` vs `passage_embed` | Claude | | installed FastEmbed |
| LangGraph: Pydantic state, list-returning conditional edges, `interrupt()` with PostgresSaver, `setup()` schema | Claude | | installed LangGraph |
| pgvector image tag `0.8.7-pg18` exists | Claude | | `docker pull` |

## D2: Intelligence
- [ ] KB ingestion + embeddings · hybrid retriever · LLM gateway · tools + allow-list · 4 core agents · retrieval metrics on dev

## D3: Integration
- [ ] Graph + specialists + verifier + human review · service + API · Streamlit UI · error matrix · Docker (api, ui, seed, test) · 5 dev incidents end to end

## D4: Proof
- [ ] Eval harness + baseline · tune on dev (before 13:30 IST) · single test run (after 13:30 IST) · security suite · perf report · docs final · demo rehearsal

## Decisions log

Each entry names the review finding in [docs/REVIEW.md](docs/REVIEW.md) it comes from.

- 2026-11-28: `generateContent`, not the Interactions API: stateless, nothing stored server-side. (spec §2.1)
- 2026-11-28: Contracts layer 0 (`schemas/`, `taxonomy.py`) importable by every layer; layer rule enforced by a test. (R35, R71)
- 2026-11-28: Budget of 5 LLM calls with 2 reserved for solution + verifier; correlation narrative off by default; change analyser deterministic. (R1, R23, R36)
- 2026-11-28: Run deadline 180 s checked before every LLM attempt; per-run token budget 25 k; orphaned runs failed on API startup. (R58–R60)
- 2026-11-28: LLM fills flat schemas; full domain models validated in code; one repair call. (R25)
- 2026-11-28: Confidence = min(model, caps) with evidence-based caps, including "main error code absent from the KB"; calibration table in the eval report. (R13, R93)
- 2026-11-28: Full-text query OR-joins terms; exact error-code boost via `kb.documents.error_codes`. (R29, R37)
- 2026-11-28: τ starts at 0.70, not 0.55, and is tuned on dev unknowns; embedder exposes `embed_query` / `embed_documents`. (R38)
- 2026-11-28: One `app.llm_calls` row per physical request replaces `llm_usage_daily`; the daily quota is a Pacific-date query over it. (R39, R91)
- 2026-11-28: `LLM_RPD` is the real AI Studio number; one stop fraction (0.9) in config. (R77)
- 2026-11-28: Masking uses keyed-hash placeholders; our IDs are never masked; patterns tightened after testing the appendix version. (R6, R63, R104)
- 2026-11-28: `rca_app` gets `search_path = orchestration` so the LangGraph checkpointer can create its tables. (R105)
- 2026-11-28: Tunables in committed `config/rca.env`; secrets only in `.env`, passed per service. (R76, R78, R108)
- 2026-11-28: Seed container generates and loads the data; embedding model baked into the image; DB on host port 5433. (R31, R75, R107)
- 2026-11-28: Incident window from structured `reported_at` (−30/+10 min), all times stored in UTC, UI shows IST. (R49)
- 2026-11-28: Medium scale simulates 72 h with ≥ 60 min gaps between incidents. (R50)
- 2026-11-28: Correlation treats latency ≥ 3× baseline p95 as failing (deadlock case); skew ties go to the deeper dependency. (R43, R51)
- 2026-11-28: `dataset_tag` on every line in a window and hidden from agents by a column grant. (R53)
- 2026-11-28: Stratified dev/test split stored in `eval.ground_truth.split`. (R55)
- 2026-11-28: `ext-payment-provider` is a service row with tier `external` and no logs. (R54)
- 2026-11-28: Review endpoint resumes paused runs and records reviews on finished ones. (R40)
- 2026-11-28: Free text with quotes is accepted; only ID fields are pattern-checked. (R61)
- 2026-11-28: Untrusted text is rendered as plain text in the UI. (R95)
- 2026-11-28: Top-1 is strict over known + noisy + cascading; acceptable categories count only for top-3 on ambiguous cases. (R85, spec §8.1)
- 2026-11-28: No-LLM baseline and the deterministic fallback report are the same code path. (R97)
- 2026-11-28: TASK.md holds the decisions log; docs/PROGRESS.md is the change summary for the project owner. (R70, R80)

## Known issues / risks

- Gemini model IDs and quotas are unverified until D1.1 is done.
- Docker Desktop must be running for the DB steps and integration tests.

## Prompt changes

| Date | Prompt | Version | Change |
|---|---|---|---|

## Next steps

- Finish D1.3–D1.7.
