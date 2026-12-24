# Design: a "Search Google" button for unknown problems

Status: replaced on 2026-12-24 by [suggested solutions from the web](2026-12-24-web-solutions-design.md), before anything was built.

## Why

When no known problem matches, a report made without the model has no fix steps, and one made with the model has only its own suggestions. Many of these errors come from public software (PostgreSQL, Kubernetes, Windows), where a web search is a useful next step. The button prepares that search and leaves the reading and judging to the engineer.

It does not make the diagnosis more accurate, and says nothing about errors that only your own systems use.

## Approaches

| Option | Result |
|---|---|
| **A. A link that opens Google in the person's browser (chosen)** | Free, no API key, works when Gemini is down. Results stay outside the report |
| B. Gemini with Google Search | Paid plan only for our two models. Google limits storing the results, which may conflict with saved reports and the response cache. Fails when Gemini fails |
| C. Google's Custom Search API | Closed to new customers; ends on 1 January 2027 |

## What the person sees

On the "What to do" tab, below the suggested steps:

```
Not in the knowledge base yet
Search the web for this error. Check the words first: they are sent to Google.

[ Could not open an outgoing connection: no free source port is left on this host ]
[ Use these words ]

Will search for: Could not open an outgoing connection: no free source port
is left on this host
[ Search Google ]
Web results are not checked by the assistant. Try nothing on a live system
before an engineer has reviewed it.
```

The words are from a saved demo run whose error, `PROXY-5050`, is in no document.

The link appears only after "Use these words". With a single button, a person could delete a server name and click at once, and the link would still hold the old text, because Streamlit updates it only after the click.

## Behaviour

- **When it shows.** The last knowledge search of the run found nothing relevant, or the error code the failure starts with is in no document. These are the two cases that already cap confidence at 0.5.
- **When it does not.** The run read no logs, no usable error message is left after cleaning, or the model is switched off.
- **Off in the real-data copy.** The page follows the `llm` value of `/health`, which is false there because `config/real.env` sets `LLM_ENABLED=false`. If the value is missing, the section stays hidden. A Gemini outage or a used-up quota does not change the value, so the button still works then. A demo without a Gemini key has no button.
- **Suggested words.** The sample message of the starting system's main error; without one, the first error message in the log findings that is not hidden as instruction-like. Mask placeholders, internal error codes, catalog system names, host names, IP addresses and long IDs are removed, and the rest is cut to 200 characters. The ticket title and description are never used.
- **Edited words** are masked again before the link is built. The page then shows exactly what will be sent.
- **The link** is `https://www.google.com/search?q=` plus the encoded words. The address is fixed in code. It opens in a new tab, and the app's server never contacts Google.
- **The report does not change.** Web results are not saved, cited, shown to the model or counted in the confidence. Human review stays as it is.
- **A fix found this way** enters the knowledge base only through the existing learned-fix steps, after an engineer has confirmed it.

## Files

| File | Change |
|---|---|
| `src/rca/ui/web_search.py` (new) | Decide whether to show the section, clean the words, build the link, draw it |
| `src/rca/ui/report_view.py` | Call it below the suggested steps |
| `src/rca/ui/health.py` | Keep the `llm` value it already reads from `/health` for the page |
| `tests/unit/test_web_search.py` (new) | The tests below |
| `SECURITY.md`, `docs/USER_GUIDE.md`, `TASK.md`, `docs/PROGRESS.md` | The new way out for data, how to use it, status |

No change to the database, API, settings, dependencies, prompts or model calls.

Masking needs `PSEUDONYM_SECRET`, which the UI container does not have and should not get. The page only has to remove values, so it calls `mask_text` with a throwaway key and drops the placeholders.

## Tests

- Shown for no relevant document and for an unknown starting code; hidden for a match, no logs, model off and a missing `llm` value.
- With two searches in a run, the last one decides.
- An email, token, IP address, host name, system name and internal code do not reach the link, whether suggested or typed.
- `&`, `#`, quotes and non-English text are encoded and cannot change the address.
- No link before "Use these words", and the link matches the words shown.
- By hand: the `PROXY-5050` incident in the demo, and the real-data copy with the section absent.

## Risks

- **Cleaning can miss something**, such as a customer or project name in an error message. The person checks the words, and the page says where they go. The words also stay in their browser history and Google account.
- **Web advice can be wrong or unsafe.** It stays outside the report, with a warning.
- **Turning Gemini on in the real-data copy also turns this on.** Permission for Gemini does not cover Google Search, so `config/real.env` needs a comment saying so, or a separate switch, before that day.

## Rollback

Remove the call in `report_view.py`, the stored value in `health.py`, and the two new files. There is no data to undo.

## Needs approval

1. Error words may go to Google Search from the demo, after the person has checked them.
2. The two new files.
