# Design: suggested solutions from the web

Status: approved by the owner on 2026-12-24, with the Add logs button, and built the same day. In the demo since then, switched off until a Tavily key is added; not tried with a real key yet.

Replaces the [Search Google button](2026-12-24-search-google-button-design.md), which left the searching to the engineer.

## Why

When the cause is unknown, or no known problem matches, the engineer gets little help. The assistant should search the web itself, suggest a solution with its sources, and let a person accept or reject it.

## Approaches

| Option | Result |
|---|---|
| **A. Tavily finds pages, our own model writes the suggestion (chosen by the owner)** | 1,000 free searches a month without a card. The model, checks and masking stay ours. Not Google. A new company receives the search words |
| B. Gemini with Google Search | Needs billing. Google limits storing results and showing them to anyone but the person who asked, which does not fit reviews by a colleague |
| C. Groq's built-in search | Price and free limit not confirmed. The search happens inside Groq, so we control less of it |

## What the person sees

On the "What to do" tab, below the suggested steps:

```
Suggested from the web · not confirmed
Possible cause   The host ran out of free source ports for outgoing connections
Steps to try     1. Count the connections in TIME_WAIT on the host   low risk   [1]
                 2. Widen the range of local ports                   medium     [2]
How to check     New connections open without this error
Sources          [1] example.org   [2] example.com
Searched for     "Could not open an outgoing connection: no free source port is left"

[ Accept: worth trying ]   [ Reject ]   Reason (optional) ____________
```

If nothing useful was found, it says so and asks for what would help: an error line, a request ID, or the action that failed.

## Behaviour

- **When it runs.** By itself, during an analysis that names no cause, finds no matching known problem, or starts with an error code no document mentions. Runs without logs count. All of these already go to a person. An analysis still starts only when someone presses Analyze or saves logs.
- **Where it runs.** One new workflow step, `web_search`, after the fact check and before the pause for review. If it fails, the report goes to review as today, with a line saying the web search did not work.
- **Search words.** The starting system's main error message; without one, the first usable error in the logs; without logs, the ticket's title and description. They are masked, then stripped of mask placeholders, internal error codes, catalog system names, host names, IP addresses and long IDs, and cut to 300 characters. If fewer than three words are left, nothing is sent.
- **The search.** One basic search, five results, safe search on, Tavily's own written answer off. The address is fixed in code. The app never opens the pages itself; it uses the extracts Tavily returns.
- **Web text is untrusted.** It passes the same instruction filter and tags as log lines.
- **The suggestion.** One model call through the gateway, with a fixed answer format: possible cause, up to five steps with risk and check, and the source of each step. Steps that cite no returned page are dropped. The model may answer "nothing useful". It is told to prefer checks before changes and to give no commands to copy.
- **The report does not change.** Cause, confidence and review reasons stay as they are. Web text is never cited as evidence.
- **Display.** Plain text. Only `https` addresses that Tavily returned become links, each shown with its site name.

## Accept or reject

- **Accept** records "worth trying". It runs nothing, does not close the incident and does not confirm the cause.
- **Reject** records the decision and the reason, and folds the suggestion away.
- Anyone who can open the incident can decide or change the decision. Who and when are stored.
- This is separate from the review of the report, which still has to be done.
- Once the incident is marked fixed, an accepted suggestion fills in the learned-fix form. The engineer corrects it to what really worked, and a lead approves it as today. Web text never enters the knowledge base by itself.

## Limits

- **One model call on top of the current five**, only when the search runs. With logs, an unknown cause can already use all five, so sharing them would leave none. Its prompt stays under 8,000 tokens, counted apart from the 18,000 of the run.
- One search per analysis, 30 a day (`WEB_SEARCH_PER_DAY`), which stays inside the free 1,000 a month.
- 10 seconds for the search. The step is skipped if less than 45 seconds of the 180 are left.
- Off when the model is off, without a Tavily key, in evaluation and regression runs (web results change, so scores would too), and in the real-data copy.

## Privacy

Tavily's [terms](https://www.tavily.com/terms) (4 May 2026) let it and its AI providers keep the search words and train on them, under a permanent licence and with no opt-out stated. Its [privacy policy](https://www.tavily.com/privacy) says words may also go to search companies such as Google.

- **Made-up data only.** `config/real.env` keeps this off on its own line. Permission for Gemini does not cover Tavily. A real-data pilot would need a separate written agreement or another provider.
- Masking does not catch every name in free text. With no logs the ticket's own words are sent, so this matters most there.

## Files

| File | Change |
|---|---|
| `src/rca/web/tavily_client.py` (new, with `__init__.py`) | The only code that calls Tavily, over `httpx`, which is already installed |
| `src/rca/agents/web_solution.py`, `src/rca/llm/prompts/web_solution.md` (new) | Choose and clean the words, ask the model, check the sources |
| `src/rca/schemas/web.py` (new), `schemas/state.py`, `schemas/llm.py`, `schemas/api.py` | The suggestion and the decision |
| `src/rca/orchestration/` (`graph.py`, `nodes.py`, `routing.py`, `budget.py`) | The new step, its trigger and its one call |
| `src/rca/db/migrations/0015_web_suggestions.sql` (new), `db/init/02_schema.sql`, `db/init/03_grants.sql`, `db/repositories.py` | Store and read it |
| `src/rca/config.py`, `config/rca.env`, `config/real.env`, `.env.example`, `docker-compose.yml`, `services/deps.py`, `errors.py` | Settings, key and wiring |
| `src/rca/services/rca_service.py`, `src/rca/api/routes.py` | The decision |
| `src/rca/ui/web_view.py` (new), `ui/streamlit_app.py`, `ui/agents.py`, `ui/learned_view.py` | The box, the step's name, filling in the learned fix |
| `RULES.md`, `REQUIREMENTS.md`, `ARCHITECTURE.md`, `DESIGN.md`, `AGENTS.md`, `CLAUDE.md`, `SECURITY.md`, `DATA_DICTIONARY.md`, `TEST_PLAN.md`, `README.md`, `docs/USER_GUIDE.md`, `TASK.md` | The new step, limit, provider and table |

**Table** `app.web_suggestions`, one row per run: search words, outcome (`suggested`, `nothing_useful`, `failed`), cause, steps, sources, decision, reason, who and when. It is deleted with its run. `rca_app` may add rows and change only the decision fields.

**API:** `GET /runs/{run_id}` gains `web_suggestion`. New: `POST /runs/{run_id}/web-suggestion/decision`.

**Settings:** `TAVILY_API_KEY` in `.env`; `WEB_SEARCH_ENABLED`, `WEB_SEARCH_PER_DAY`, `WEB_SEARCH_TIMEOUT_S` in `config/rca.env`.

## Tests

- The step runs for an unknown cause, no match, an undocumented code and no logs; not for a confident match, model off, no key, evaluation, the daily limit or too little time.
- No email, token, IP address, host, system name or internal code reaches Tavily.
- An instruction hidden in a web page is kept from the model. A step with an invented source is dropped. A non-`https` address never becomes a link.
- Tavily's refusals (401, 429, 432), a timeout and unreadable answers leave a normal report waiting for review.
- The report, confidence and review reasons are the same with and without the step.
- Accept, reject and a changed decision are stored; someone who cannot open the incident gets 404.
- A paused run saved before the update can still be reviewed.
- Unit tests use a fake Tavily. By hand, with the owner's key: `PROXY-5050`, and INC-2002, which has no logs.

## Risks

- **A vague ticket gives a vague answer.** For "Something went wrong" expect general checks or "nothing useful", not the root cause.
- **Web advice can be wrong or unsafe.** It is labelled, carries a risk level, and a person decides.
- **Quality is unmeasured.** Before relying on it, try about ten unknown incidents and count how many suggestions are accepted.

## Rollback

Set `WEB_SEARCH_ENABLED=false` and restart the API: no search runs, and saved suggestions stay readable. To remove it fully, restore the old image, then drop `app.web_suggestions`.

## Approved

1. A new outside company, Tavily, receives cleaned error words, or ticket words when there are no logs, from the demo.
2. The new workflow step and a sixth model call when it runs.
3. The new table, API address, settings and files.
4. **Optional, recommended:** an **Add logs** button on an existing incident. Today logs can be given only while creating one, so an engineer who finds the real error line later cannot add it and search again. This reverses a decision of 2026-12-24; the form and the API already exist.
