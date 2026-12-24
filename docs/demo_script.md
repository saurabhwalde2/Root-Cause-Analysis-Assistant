# Demo script (10 minutes)

For a live demo to an engineering manager. It uses the demo database as it stands: 62 synthetic internal IT incidents
over 15 days (`SCALE=large`). Loading a different size changes what each incident number means, so pick new
examples if you do. The IT results in EVALUATION.md were measured on this kind of incident; the held-out test
split is the older online-shop data.

## Before the audience arrives (5 minutes)

```powershell
docker compose up -d db api ui
docker compose ps                      # api healthy, ports on 127.0.0.1 only
```

- Open http://127.0.0.1:8501 and sign in with a lead account ([USER_GUIDE.md](USER_GUIDE.md), section 0, if you have none); a member would see no demo incidents. Open INC-2118 without analysing it: the page should say "AI model on" and show the AI requests left today.
- Open INC-2004 and INC-2655. Both already have a saved report, which opens without using any AI requests. Keep them open in two tabs as a fallback.
- Leave INC-2118 alone until step 5. If it is analysed with the model first, step 5 may show the stored answers instead of the fallback.
- For a live run, press **Analyze again** on INC-2004 once while rehearsing. It can use up to 5 AI requests, 6 with a web search.
- Have EVALUATION.md and ARCHITECTURE.md open in the editor.
- If the quota is low or the network is down: the backup recording is `docs/demo_recording.mp4` (record it after the rehearsal).

## 1. The problem (1 minute)

The first hour of an incident goes on reading logs across services, working out which one failed first, and searching old tickets and runbooks. Errors are loudest at the edge (the gateway), away from the fault.

## 2. How it works (1.5 minutes): ARCHITECTURE.md, the agent graph

- Log analysis and then error correlation find the **first failing service** from traces, not the loudest one.
- Specialists join only when their trigger fires: the cascade analyser for spreading failures, the change analyser for a deploy shortly before.
- Knowledge search: hybrid retrieval (vectors, full text, exact error codes) over known issues, postmortems and runbooks.
- Solution writes the report; the verifier checks every citation and that the category is backed by a retrieved document.
- Bounded: at most 5 model calls a run, a 180 s deadline, and the assistant never runs a fix.

## 3. A failure that spreads (2.5 minutes): INC-2004

- Pick **INC-2004**, "MFA prompts not arriving": search for 2004 on the Incidents page and press **Investigate**. Its saved report opens. To show a live run, press **Analyze again**; each step is listed as it finishes.
- Point out the verdict: "A key or secret does not match" (AUTH_KEY_MISMATCH). The MFA provider rejects the API key after a key rotation. It started in **mfa-service**, and the assistant's confidence is **High**. The VPN and the sign-in service were failing too, but only because they depend on MFA.
- Open **How it worked this out**. *Traced how it spread* ran because the errors moved from mfa-service to the services that call it. *Looked for recent changes* ran because change CHG-186, a key rotation, came shortly before the first error.
- Open **Supporting evidence**: the log line where the MFA provider refused the key with "401 Unauthorized", the change, and known issue KI-126.
- Back in **What to do**: restore the previous key, or activate the new one at the provider. Each step says where, how and how to check it, and that it came from KI-126. The assistant never runs them.
- The report asks for a person because this is a critical (SEV1) incident, even with **High** confidence. Show the choices in **Check the report**. Saving an answer completes the run, so save only if you don't need it for another demo.

## 4. A cause nobody has documented (1.5 minutes): INC-2655

- Open **INC-2655**, "Some websites fail at random". The web proxy has run out of network ports, and no document in the knowledge base describes that.
- The verdict is "Cause not found in the knowledge base" (UNKNOWN), starting in **web-proxy**, with **Low** confidence, and a person must check it.
- Under **Other possible causes it considered**, the model's own suggestion was "No free network addresses or ports left" (ADDRESS_POOL_EXHAUSTED). It was turned down because no document backs it. The assistant says where to look and admits it does not know why.

## 5. Resilience (1 minute): no usable model

```powershell
$env:GEMINI_API_KEY = "invalid-key-for-demo"; $env:GROQ_API_KEY = "invalid-key-for-demo"; docker compose up -d api
```

- Analyze **INC-2118**, "Many staff locked out of their accounts". Both providers refuse every call (with only the Gemini key broken, Groq would answer if it is switched on), so each step uses its fixed rules, and a report still arrives. In the recorded run without a model it named a password attack (CREDENTIAL_ATTACK) on **sso-idp**, with **Low** confidence, and asked for a person to check it.
- Restore the real keys:

```powershell
Remove-Item Env:GEMINI_API_KEY, Env:GROQ_API_KEY; docker compose up -d api
```

## 6. Results (1 minute): EVALUATION.md

- The held-out test split (25 online-shop incidents) and the no-LLM baseline side by side, per difficulty.
- On the 15-day IT data, 52 incidents (2026-12-24): the full system named the right cause in 43 of 44 cases that have one, and the baseline in 37 of 44. All 8 unknown causes were left as UNKNOWN. The ten newest problem types were measured separately.
- Say that the data is synthetic, with few incidents and one model, so these numbers are an upper bound for real logs.
- Say it before anyone asks: on the test split, the no-model baseline gets the same categories and origins and scores better on automatic fix coverage (0.83 against 0.57). What the model adds is calibration (8 of 25 reports sent to review, against all 25) and readable reasoning. The fix-step cause was found and fixed afterwards. A second test run (2026-12-01) put the model ahead on fix steps: 0.88 against the baseline's 0.83 under the same rule.

## 7. Next steps (0.5 minute): docs/manager_summary.md

A 4 to 6 week pilot: one real log source, a paid tier or self-hosted model, company single sign-on, and an evaluation on 50 to 100 real past incidents.

## If something goes wrong

| Symptom | What to do |
|---|---|
| "The app's server is not answering" | `docker compose up -d api`, wait for "healthy" in `docker compose ps` |
| "Today's AI allowance is used up" | Carry on. Reports are evidence-only and say so, which is the same fallback step 5 shows. |
| A run takes over 30 s | The rate limiter is pacing requests; switch to the tab with the saved report |
