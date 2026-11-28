# Demo script (10 minutes)

For a live demo to an engineering manager. Every incident below is from the **dev** split, so the
demo never touches the cases the reported results were measured on.

## Before the audience arrives (5 minutes)

```powershell
docker compose up -d db api ui
docker compose ps                      # api healthy, ports on 127.0.0.1 only
```

- Open http://127.0.0.1:8501. The sidebar should say "API ok · LLM on" and show the requests left today.
- Run INC-2253 and INC-2736 once each, so their answers are cached and the live demo is instant even if the network is slow. Leave both runs open in other tabs as a fallback.
- Have EVALUATION.md and ARCHITECTURE.md open in the editor.
- If the quota is low or the network is down: the backup recording is `docs/demo_recording.mp4` (record it after the rehearsal).

## 1. The problem (1 minute)

The first hour of an incident goes on reading logs across services, working out which one failed first, and searching old tickets and runbooks. Errors are loudest at the edge (the gateway), not where the fault is.

## 2. How it works (1.5 minutes): ARCHITECTURE.md, the agent graph

- Log analysis → error correlation finds the **first failing service** from traces, not the loudest one.
- Specialists join only when their trigger fires: the cascade analyser for spreading failures, the change analyser for a deploy shortly before.
- Knowledge search: hybrid retrieval (vectors, full text, exact error codes) over known issues, postmortems and runbooks.
- Solution writes the report; the verifier checks every citation and that the category is backed by a retrieved document.
- Bounded: at most 5 model calls a run, a 180 s deadline, and the assistant never runs a fix.

## 3. A cascading incident, live (2.5 minutes): INC-2253

- Pick **INC-2253 · SEV2** in the sidebar and press Analyze. The agent trace fills in step by step.
- Point out: root cause **DB_POOL_EXHAUSTION**, origin **payment-service** (not the gateway, which logged the most errors).
- Open **Agent trace**: "why it ran" shows which specialists were triggered and why.
- Open **Evidence**: the cited log lines (masked: no emails or card numbers) and the known issue KI-007 the answer comes from.
- Fix steps carry a risk label and the note "the assistant never runs them". Approve the report.

## 4. An unknown incident (1.5 minutes): INC-2736

- Analyze **INC-2736**. It's a worker-pool deadlock that no document in the knowledge base describes.
- The answer is **UNKNOWN** with origin **inventory-service**, confidence 0.50, and "Review (required)" with the reasons: low confidence, root cause unknown.
- The point: it names where to look and says it doesn't know why, instead of guessing a plausible category. (Before the grounding rule, the model answered CACHE_TIMEOUT here.)

## 5. Resilience (1 minute): no usable model

```powershell
$env:GEMINI_API_KEY = "invalid-key-for-demo"; docker compose up -d api
```

- Analyze **INC-2702**. Every model call is rejected, each agent falls back to its deterministic path, and the report still arrives: category from the best matching known issue, confidence capped at 0.4, marked "Deterministic report", review required.
- Restore the real key:

```powershell
Remove-Item Env:GEMINI_API_KEY; docker compose up -d api
```

## 6. Results (1 minute): EVALUATION.md

- The test split (25 incidents, run once with a frozen configuration) and the no-LLM baseline side by side, per difficulty.
- Say plainly: synthetic data, n = 25, one model. These numbers are an upper bound for real logs.

## 7. Next steps (0.5 minute): docs/manager_summary.md

A 4–6 week pilot: one real log source, a paid tier or self-hosted model, authentication, and an evaluation on 50–100 real past incidents.

## If something goes wrong

| Symptom | What to do |
|---|---|
| Sidebar: "API not reachable" | `docker compose up -d api`, wait for "healthy" in `docker compose ps` |
| "LLM quota reached" banner | Carry on: reports are evidence-only and say so. That is itself part of the resilience story. |
| A run takes over 30 s | The rate limiter is pacing requests; switch to the pre-run tab |
