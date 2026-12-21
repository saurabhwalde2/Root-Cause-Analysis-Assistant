# Source doc 03 — §1 Business and technical understanding

> Received from the user on 2026-11-28. Kept verbatim as the reference input (tables converted to Markdown).

## 1. Business and technical understanding

### What are we building, and why?

We are building an assistant that does the first hour of an incident investigation in about a minute. Given an incident, such as "checkout is failing since 10:42", it reads the relevant logs and finds the errors that matter. It traces how one failure spread across services, then checks whether the team has seen this problem before in its known-issue list, past postmortems and runbooks. It answers with two things: the probable root cause, with its evidence and a confidence level, and the recommended solution, with verification steps. A human engineer always makes the final call.

The POC also has a learning goal. It exercises the three core techniques of agentic AI on a realistic problem:

- **Tool calling** — The LLM does not read the database directly. It asks for data by calling typed, read-only functions (e.g. `query_logs(service, start, end, level)`), and the code decides what is allowed.
- **RAG** — Before answering, the assistant retrieves relevant known issues and runbooks and must cite them. It never relies on what the model "remembers".
- **Reasoning chains** — The analysis runs as explicit, inspectable steps: observe → correlate → hypothesise → find evidence → recommend → verify. Each step's output is a validated object, not free text.

### What business problem does it solve?

- **Slow diagnosis drives downtime cost.** In most incidents, finding the cause takes far longer than applying the fix. Engineers jump between dashboards, grep logs across services, and search wikis and old tickets.
- **Knowledge is scattered and tribal.** The fix for "connection pool exhausted after a deploy" often lives in a postmortem one person remembers. RAG makes that knowledge findable by everyone, including at 3 a.m.
- **Cascades mislead people.** The service that shouts loudest (the API gateway returning 502s) is rarely the cause. Correlating by trace ID and timeline points to the first failing dependency.
- **Inconsistent quality.** Junior on-call engineers get the same structured method and evidence trail as seniors.

### Who will use it?

| User | What they do with it | What they need from it |
|---|---|---|
| On-call / SRE engineer | Submits an incident, reads the root cause and runbook steps, approves or corrects. | Speed, evidence links, honest "I don't know". |
| Application developer | Checks whether a failure in their service is the cause or a victim. | Timeline per correlation ID, origin service. |
| Support / NOC (L1–L2) | Triage before escalating; attaches the RCA summary to the ticket. | Plain-language summary, severity, who to escalate to. |
| Engineering manager | Reviews accuracy and time saved; decides on investment. | Evaluation report, cost, risks. |

### How it works: a real-world example

Incident INC-2041 (synthetic): "Customers report checkout failures (HTTP 502) since 10:42. Severity: high."

1. **Intake (no LLM).** The request is validated with Pydantic, and the window is set to 10:27–10:57 (±15 min). Emails, IPs and card-like numbers in the incident text are masked.
2. **Log Analysis Agent.** It calls `get_error_summary(window)` and `query_logs(service="payment-service", level="ERROR")`. It finds 2,140 errors: api-gateway 502s (1,610), order-service ORD-5003 upstream timeout (402), payment-service PAY-4012 DB pool exhausted (128, first seen at 10:41:07). It also notices a DEPLOY event for payment-service v2.14.0 at 10:39.
3. **Error Correlation Agent.** It groups errors by correlation ID and follows the dependency graph (gateway → order → payment → postgres-payments). The earliest error in 93% of failing traces is PAY-4012. Origin: payment-service. Pattern: cascading failure, so the Cascade Analyzer is activated. A deploy happened 2 minutes before the first error, so the Change Analyzer is activated.
4. **Knowledge Search Agent.** Hybrid search on "PAY-4012 DB pool exhausted after deploy payment-service" returns known issue KI-007 ("Connection pool too small after config reset"), postmortem PM-2025-031 and runbook RB-DB-02.
5. **Solution Agent.** It produces a structured RootCauseReport: "v2.14.0 reset DB_POOL_MAX from 50 to 10. Under normal load the pool is exhausted, payment calls time out, and order-service and the gateway cascade." Category DB_POOL_EXHAUSTION, confidence 0.82. Fix: roll back or set DB_POOL_MAX=50, restart pods, watch PAY-4012 fall to 0 within 5 min. It cites KI-007#c2, RB-DB-02#c1 and log IDs 88123 and 88140.
6. **Verifier.** Every citation exists and was actually retrieved, and every claim maps to evidence. Confidence ≥ 0.6, so the report is shown with an "Approve / Correct" box. A rejected or corrected answer is stored as feedback.

### Business and technical benefits

**Business**
- Lower mean time to detect cause (MTTD) and to resolve (MTTR). The POC measures assistant latency and accuracy; the time saved is estimated from these.
- Reuse of institutional knowledge (postmortems become searchable answers).
- Consistent, auditable RCA write-ups attached to tickets.
- Near-zero running cost for the POC (free tier plus local components).

**Technical**
- One Postgres for relational data, vectors and full-text: one system to operate.
- A modular agent design: new specialist agents plug into a registry.
- A model-agnostic LLM gateway: swap Gemini model, tier or provider via config.
- A built-in evaluation harness, so every change is measured, not guessed.
- A path to Google ADK or other frameworks without a rewrite.

### Within and outside POC scope

**In scope**
- Synthetic logs for ~9 services, 12 failure types, normal traffic, cascades, ambiguous and unknown cases.
- 4 core agents + 3 conditional (Cascade, Change, Verifier) + human review.
- Hybrid RAG over known issues, postmortems and runbooks.
- Structured outputs, citations, confidence, abstention ("unknown").
- FastAPI API, Streamlit UI, Docker Compose, Postgres + pgvector.
- PII masking, prompt-injection defences, least-privilege DB roles.
- Pytest suite plus an evaluation report on 40 labelled incidents.

**Out of scope (documented as future)**
- Real log or monitoring integrations; streaming ingestion.
- Metrics/traces as data sources (only logs and deploy events).
- Automatic remediation. The assistant never executes fixes.
- Authentication, multi-tenancy, RBAC, SSO.
- Natural-language-to-SQL (the LLM never writes SQL).
- Fine-tuning, reranker models, Kubernetes, cloud deployment.
- Production SLAs, high availability, cost at scale.

### How to explain this POC to your manager

**30-second version**

"I'm building a four-day proof of concept of an AI assistant for incident triage. You give it an incident; it reads the logs, links errors across services, checks our known issues and past postmortems, and tells us the most likely root cause and fix, with evidence and a confidence score. A human always approves. It runs entirely on my laptop with synthetic data and free tools. At the end I'll show a live demo and an accuracy report on 40 test incidents, so we can decide with numbers whether it's worth piloting on real data."

| Manager question | Answer |
|---|---|
| What does it cost? | ₹0 for the POC: free Gemini tier, open-source stack, local Docker. A pilot on real data would need a paid Gemini tier (or a self-hosted model) for privacy. |
| Is our data safe? | The POC uses only synthetic data, because the free tier allows Google to use prompts for product improvement. Masking and least-privilege access are built in from day one. |
| How will we know it works? | A labelled test set with targets: ≥ 70% correct root cause on known patterns, ≥ 85% in the top 3, correct "unknown" on novel cases, zero fabricated citations. |
| What are the risks? | Wrong answers stated confidently (mitigated by citations, a verifier and human approval); free-tier limits (mitigated by caching and a small call budget); synthetic data being easier than real data (stated in the report). |
| What happens next if it works? | A 4–6 week pilot: connect one real log source, a paid tier, auth, and an evaluation on 50–100 real past incidents. |
