# Source doc 11 — §9 Research and references

> Received from the user on 2026-11-28. Kept verbatim as the reference input (tables converted to Markdown). I haven't opened the links; I'll check them while doing the Day 1 research.

## 9. Research and references

### 9.1 What to research before writing code (Day 1, about 1.5–2 hours, time-boxed)

| Topic | What exactly to find out | Why it matters for this POC | Time |
|---|---|---|---|
| Gemini models, quota, terms | Which Flash/Flash-Lite IDs are stable today; your project's RPM/RPD per model in AI Studio; current free-tier data-use wording; region rules. | Determines the model ID in .env, the call budget, the rate-limiter numbers, and what data you may send. | 20 m |
| google-genai SDK | Structured output with Pydantic (response_schema, .parsed); manual function calling (function_calls, function responses, disabling automatic calling); thinking_level; usage metadata fields; timeouts and error types; whether tools + schema can be combined for your model. | The LLM gateway is the riskiest integration. Knowing exact field names saves hours. | 25 m |
| LangGraph | StateGraph with Pydantic state; reducers; conditional edges returning a list (parallel fan-out and join); interrupt() + Command(resume=…); PostgresSaver setup; recursion_limit; streaming updates. | The on-demand agents, bounded loops and human review all depend on these. | 25 m |
| pgvector + Postgres FTS | HNSW index creation and ef_search; the cosine operator <=>; Python adapter registration; websearch_to_tsquery, ts_rank_cd; Reciprocal Rank Fusion. | The hybrid retriever is one SQL statement, so get it right once. | 15 m |
| FastEmbed | Model list and dims; cache directory; first-run download size and time. | Docker image and volume design; offline behaviour. | 5 m |
| LLM security | OWASP Top 10 for LLM apps (prompt injection, excessive agency, sensitive information disclosure, unbounded consumption). Indirect prompt injection via retrieved data. | Logs and KB are untrusted input. Designing the guards early is cheaper than retrofitting them. | 10 m |
| Evaluating RAG/agents | RAGAS concepts (faithfulness, context precision/recall); Recall@k/MRR; LLM-as-judge pitfalls. | Defines the metrics you will report on Day 4 (reading can be done the evening of Day 1). | 10 m |

**Note on security frameworks.** This plan maps controls to the OWASP Top 10 for LLM Applications 2025. OWASP's GenAI project has since published a 2026 edition and agentic-application guidance. Check whether categories were renumbered before you finalise SECURITY.md.

### 9.2 Reference list

**Gemini API (official)**
- [Models overview](https://ai.google.dev/gemini-api/docs/models) · [Gemini 3.5 Flash-Lite model page](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite)
- [Pricing (free vs paid, "used to improve our products")](https://ai.google.dev/gemini-api/docs/pricing)
- [Rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) · [Deprecations](https://ai.google.dev/gemini-api/docs/deprecations) · [Release notes](https://ai.google.dev/gemini-api/docs/changelog)
- [Gemini API Additional Terms of Service](https://ai.google.dev/gemini-api/terms)
- [Structured outputs](https://ai.google.dev/gemini-api/docs/structured-output) · [Function calling](https://ai.google.dev/gemini-api/docs/function-calling)
- [Interactions API overview (storage, retention)](https://ai.google.dev/gemini-api/docs/interactions-overview)
- [Gemini Embedding 2](https://ai.google.dev/gemini-api/docs/models/gemini-embedding-2) · [google-genai Python SDK](https://github.com/googleapis/python-genai)

**Orchestration and agents**
- [LangGraph: interrupts (human-in-the-loop)](https://docs.langchain.com/oss/python/langgraph/interrupts)
- [LangGraph Python reference](https://reference.langchain.com/python/langgraph/) · [LangGraph on GitHub](https://github.com/langchain-ai/langgraph)
- [Google ADK 2.0 (release notes, 1.x → 2.0 changes)](https://adk.dev/2.0/) · [adk-python](https://github.com/google/adk-python)
- [Anthropic: Building effective agents](https://www.anthropic.com/engineering/building-effective-agents), workflows vs agents and why simple patterns win.
- [Anthropic: Writing effective tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents)

**Data, retrieval and embeddings**
- [pgvector](https://github.com/pgvector/pgvector) · [pgvector-python](https://github.com/pgvector/pgvector-python) · [Docker image tags](https://hub.docker.com/r/pgvector/pgvector)
- [PostgreSQL full-text search](https://www.postgresql.org/docs/current/textsearch.html)
- [FastEmbed](https://github.com/qdrant/fastembed) · [FastEmbed supported models](https://qdrant.tech/documentation/embeddings/fastembed/)
- [Anthropic: Contextual Retrieval](https://www.anthropic.com/news/contextual-retrieval), the idea behind our per-chunk contextual header and hybrid search.
- Cormack, Clarke & Büttcher (SIGIR 2009), "Reciprocal Rank Fusion outperforms Condorcet and individual rank learning methods".

**Application stack**
- [uv](https://docs.astral.sh/uv/) · [uv in Docker](https://docs.astral.sh/uv/guides/integration/docker/)
- [FastAPI](https://fastapi.tiangolo.com/) · [Streamlit](https://docs.streamlit.io/)
- [Pydantic](https://docs.pydantic.dev/latest/) · [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
- [psycopg 3](https://www.psycopg.org/psycopg3/docs/) · [tenacity](https://tenacity.readthedocs.io/) · [pytest](https://docs.pytest.org/) · [Ruff](https://docs.astral.sh/ruff/)
- [Docker Compose](https://docs.docker.com/compose/) · [Google Antigravity](https://antigravity.google/)

**Security and privacy**
- [OWASP Top 10 for LLM & GenAI](https://genai.owasp.org/llm-top-10/)
- [Microsoft Presidio](https://microsoft.github.io/presidio/), a production-grade PII detection option.

**Evaluation and domain**
- [Es et al., RAGAS: Automated Evaluation of Retrieval Augmented Generation](https://arxiv.org/abs/2309.15217)
- [Yao et al., ReAct: Synergizing Reasoning and Acting in Language Models](https://arxiv.org/abs/2210.03629)
- [Google SRE Book: Postmortem Culture](https://sre.google/sre-book/postmortem-culture/), the structure of good postmortems (your KB format).
