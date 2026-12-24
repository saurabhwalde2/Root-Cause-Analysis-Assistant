# Suggested solutions from the web: build plan

**Goal:** when the cause is unknown or no known problem matches, the assistant searches the web, suggests a solution with sources, and a person accepts or rejects it. Existing incidents get an **Add logs** button.

**Architecture:** one new non-critical graph step, `web_search`, between the verifier and human review. Tavily (over `httpx`) returns extracts; one gateway call writes the suggestion; code checks the sources. The suggestion lives in its own table, never in the report.

**Spec:** [2026-12-24-web-solutions-design.md](../specs/2026-12-24-web-solutions-design.md), approved by the owner on 2026-12-24 with Add logs. Built in one session, no commits (git is out of scope).

## Rules for every task

- Made-up data only. Off in `config/real.env`, with the model off, without a key, and in evaluation and test runs.
- The report, its confidence and its review reasons never change because of this step.
- One search and one model call per run, outside the existing five calls and 18,000 tokens. 30 searches a day. 10 s for the search. Skipped with under 45 s left.
- Web text is untrusted: filtered and tagged for the model, plain text on the page, `https` links only.

## Tasks

- [x] **1 Search client.** `schemas/web.py`: `WebPage(title, url, content)`, `WebStep`, `WebSource`, `WebSuggestion(outcome, query, cause, steps, sources, problem)`, protocol `WebSearch.search(query) -> list[WebPage]`. `web/tavily_client.py`: `TavilyClient(api_key, timeout_s, transport=None)`. `errors.WebSearchError`. Settings and compose. Tests: `test_tavily_client.py`.
- [x] **2 Agent.** `agents/web_solution.py`: `clean_words(text, secret) -> str`, `search_words(incident, findings, correlation, knowledge, secret) -> str`, `run(...) -> WebSuggestion`. Prompt `web_solution.md`. Tests: `test_web_solution.py`.
- [x] **3 Workflow and storage.** `routing.needs_web_search(state) -> str | None`, `routing.route_to_review`, `nodes.web_search_node`, `allowance("web_search") == 1`; table `app.web_suggestions` (migration 0015); `Repository.save_web_suggestion`, `web_searches_today`, `decide_web_suggestion`; `get_run` returns `web_suggestion`. Tests: routing, node, roles, graph on `rca_test`.
- [x] **4 Decision and page.** `POST /runs/{run_id}/web-suggestion/decision` with `{decision, reason}`; `ui/web_view.py`; learned-fix form filled from an accepted suggestion. Tests: API, page.
- [x] **5 Add logs** on an existing incident, reusing the logs step. Test: page.
- [x] **6 Checks and docs.** Whole suite, Ruff, mypy, then the documents named in the spec.

## Inputs most likely to go wrong

- A vague ticket ("Something went wrong"): the search runs, and the page can say nothing useful was found.
- A ticket with fewer than three usable words: nothing is sent.
- A Java class name such as `java.net.SocketTimeoutException` must survive the host-name filter.
- A run paused before the update has no suggestion: the page and the review still work.
- A page address with `javascript:`, `http:` or a user name in it never becomes a link.
