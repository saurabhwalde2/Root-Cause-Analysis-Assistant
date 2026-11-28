# Source doc 02 — Start here

> Received from the user on 2026-11-28. Kept verbatim as the reference input (tables converted to Markdown).

## Start here

This document is written for one engineer (you), working alone for four focused days, building a demonstrable POC on a laptop with Docker Desktop. Each section can be read on its own. Section 7 contains copy-paste prompts for AI coding assistants (Claude, ChatGPT, Antigravity). Every prompt carries the same shared context block, so the assistant keeps to the architecture even when you give it a single phase in isolation.

## The one-paragraph design

A FastAPI backend runs a LangGraph state machine with four core agents: Log Analysis, Error Correlation, Knowledge Search and Solution. Two specialist agents (Cascade Analyzer, Change Analyzer) and a Verifier join only when the data calls for them. Agents call a small set of read-only, typed tools over PostgreSQL. Known issues, past incidents and runbooks are retrieved by hybrid search: pgvector similarity plus Postgres full-text, fused with Reciprocal Rank Fusion. Embeddings come from a local FastEmbed model, so log text never leaves the machine for embedding. Reasoning uses Gemini 3.5 Flash-Lite on the free tier, behind a single gateway that masks PII, rate-limits, caches, retries and forces Pydantic-validated output. A Streamlit page submits an incident, shows the agent trace, the probable root cause with evidence, and the recommended fix, and lets a human approve or correct it.

## Assumptions

| Assumption | Why it matters / what to do if it is wrong |
|---|---|
| You have intermediate Python and basic SQL/Docker skills. | The estimates assume this. If LangGraph is new to you, budget an extra 1–2 hours on Day 2 (or use the plain-Python fallback in §2). |
| No real company logs will be used; everything is synthetic. | Required anyway: on the free tier, Google may use prompts to improve its products (see verified facts). Real logs would need a paid tier or a local LLM. |
| Single user, local only, no authentication. | All ports bind to 127.0.0.1. Authentication is listed as a production item. |
| Laptop with ≥ 16 GB RAM, Docker Desktop, ~10 GB free disk, internet access. | The local embedding model is small (ONNX, CPU). No GPU required. |
| You are in India (or another region where the free Gemini API tier is available). | Google's terms restrict apps offered to users in the EEA, Switzerland and the UK to paid services. Not an issue for a private local POC in India. |
| "Spin up additional agents on demand" means conditional agents selected at runtime from a fixed, reviewed set. It does not mean agents that the LLM writes or invents. | Letting an LLM create arbitrary agents or tools is unsafe and untestable in 4 days. Our design keeps the decision dynamic but the capabilities fixed. |
| Logs arrive as a batch (files loaded into Postgres), not as a live stream. | Streaming ingestion (Kafka/OpenTelemetry collector) is a production extension. |

## Verified facts that shape the design (checked 25 Nov 2026)

Model names, quotas and terms change frequently. Gemini 2.0 Flash was shut down on 1 June 2026, and 2.5 is now restricted. Re-check the rows marked volatile on Day 1 morning (≈15 minutes).

| Topic | What the official sources say | Design consequence |
|---|---|---|
| Current Gemini text models *(volatile)* | Google's model list shows stable gemini-3.8-flash ("most intelligent Flash"), gemini-3.6-flash, gemini-3.5-flash-lite ("fastest 3.5") and gemini-3.1-flash-lite (shutdown date 7 May 2027). Gemini 2.5 models are "not deprecated, limited access" to users who used them before; Google recommends 3.5 Flash-Lite or 3.8 Flash for new projects. Secondary reports say 2.5 requests will be rerouted to newer models from 1 Dec 2026. | Default gemini-3.5-flash-lite; optional gemini-3.8-flash for the final synthesis; fallback gemini-3.1-flash-lite. Never hard-code model IDs; they live in .env. |
| Free-tier quota *(volatile)* | Google's rate-limit page publishes no free-tier numbers. It points you to your project's limits in AI Studio. Daily quotas reset at midnight Pacific time. Developers who checked their own free projects reported (Sep/Oct 2026) about 5 RPM / 20 requests per day for Flash and 15 RPM / 500 requests per day for Flash-Lite. | 20 requests/day on Flash is too few for development plus evaluation, so Flash-Lite is the workhorse. Budget ≤ 5 LLM calls per analysis, throttle to 12 RPM, cache every response. |
| Free-tier data use | Gemini API Additional Terms (effective 23 Mar 2026): for unpaid services Google uses submitted content and responses to improve its products, and human reviewers may read them. Google's advice: do not submit sensitive, confidential or personal information. On the paid tier, content is not used to improve products. | Synthetic data only. Mask PII before every LLM call. Keep embeddings local. Document this in SECURITY.md. |
| Capabilities of 3.5 Flash-Lite | Function calling, structured outputs, thinking, caching and Batch API are supported. The input limit is 1,048,576 tokens and output is 65,536. It defaults to minimal thinking, and Google advises medium/high for multi-step tool-using sub-agents. For Gemini 3.x, Google strongly recommends leaving temperature/top_p/top_k at defaults. | Use thinking_level="low" for extraction steps and "medium" for tool loops and synthesis. Do not tune temperature. |
| API surface | Google now recommends the Interactions API for new projects (GA June 2026). generateContent "remains fully supported". Interactions are stored by default (1-day retention on the free tier) unless store=false. Automatic function calling (Python) and explicit caching are still generateContent-only. | POC uses generateContent, which is stateless (LangGraph owns the state) and has mature Pydantic support. It sits behind an LLMGateway port, so an Interactions adapter (with store=False) can be added later. |
| Embeddings | gemini-embedding-2 is free on the free tier (with the same data-use terms) and outputs 128–3072 dims (recommended 768/1536/3072). FastEmbed's default BAAI/bge-small-en-v1.5 is 384-dim, MIT-licensed and runs on CPU via ONNX. | Use FastEmbed locally: no quota, no data egress. Gemini Embedding 2 stays a documented alternative. |
| pgvector | Latest release 0.8.7 (2 Oct 2026) fixes an IVFFlat index-build buffer overflow (CVE). 0.8.2 fixed an HNSW parallel-build CVE. Docker tags follow `<version>-pg<major>`, e.g. 0.8.2-pg18. | Pin pgvector/pgvector:0.8.7-pg18 (confirm the tag on Docker Hub). Use HNSW, not IVFFlat. |
| LangGraph | 1.x is stable (1.0 Oct 2025; 1.2 May 2026; 1.2.x patches through autumn 2026). Python 3.10+. Postgres checkpointer via langgraph-checkpoint-postgres. Human-in-the-loop via interrupt(), which requires a checkpointer. | Justified: conditional routing, bounded loops, human review and resumable runs come built in. |
| Google ADK | ADK Python 2.0 GA 19 May 2026; it introduced a graph-based Workflow Runtime. Plain Python functions can be wrapped as tools. | Keep agent logic and tools framework-free (plain typed functions), so an ADK adapter can be written later. |
| Antigravity | Google's agent-first IDE launched Nov 2025 as a free preview. Version 2.0 (2026) reportedly remains free for individuals with paid higher tiers. Gemini CLI consumer access ended 18 Jun 2026. | Either VS Code or Antigravity works. The repo docs (AGENTS.md, RULES.md) are the portable context for any assistant. |

## Is four days realistic? Honest trade-offs

Yes, for a focused POC: one flow, synthetic data, one model provider, a simple UI and a measured evaluation. These parts of the original ask are not realistic in four days, with the practical alternative for each:

| Unrealistic in 4 days | Practical alternative in this plan |
|---|---|
| Agents that the LLM creates freely "on demand" | A registry of pre-built specialist agents, selected by deterministic rules plus the LLM's structured signals (§3.8). |
| Integration with real log platforms (ELK, Splunk, Datadog, CloudWatch) | File-based ingestion into Postgres behind a LogSource interface. Real connectors come later. |
| Statistically strong accuracy claims | 40 labelled synthetic incidents give a directional signal with clear caveats (§8). |
| Heavy LLM-as-judge evaluation on free quota | Mostly deterministic metrics (label match, citation validity, Recall@k). LLM judging only on a 10-case sample. |
| Production security (SSO, RBAC, audit, secrets vault) | Mandatory POC safeguards (§5) with a written production backlog. |

## Scope-cut ladder (use in order if you fall behind)

1. Drop the Interactions-API adapter and the gemini-3.8-flash option (keep one model).
2. Merge the Cascade and Change analyzers into one "Specialist" node.
3. Streamlit calls the service layer directly; skip the FastAPI container.
4. Cut the evaluation set from 40 to 20 incidents.
5. Replace the LLM in the Error Correlation agent with its deterministic core only (it already works without the LLM).

**Never cut:** masking, read-only tools, structured outputs, citation validation, the eval/KB separation, or the demo checklist.
