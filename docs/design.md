# Signalbox: design

**Status:** approved by Maggie on 29 December 2026. The README says what is built so far.
**Date:** 29 December 2026

## 1. What it is and why

Signalbox is a gateway that sits between an AI app and its model provider. It records what every AI call costs and how it performs, switches models when one fails, and blocks a code change that makes answers worse.

It solves a problem Maggie's own apps have already had. Groq retired the Llama 3.3 70B model LeadScout was using, so the model had to be changed. LeadScout also falls back to offline rules when AI fails, which is good for users but means a long failure can go unseen.

**Goals**
1. LeadScout, then ForgeAI, then PitchMirror run through Signalbox.
2. When a model fails, calls move to an approved backup without anyone stepping in.
3. A pull request that lowers answer quality can't be merged.
4. Every number on the resume comes from a saved, repeatable test.

**Not in version one:** billing, team accounts, public signup, a prompt editor, streaming replies, image input, agents or tools.

**This has failed if** it leaks lead details, makes an app less reliable than it was, or becomes a dashboard that never changes a decision.

## 2. Approaches considered

| Approach | Trade off | Decision |
|---|---|---|
| A. Gateway | Mostly a settings change in each app and can switch models, but sits in the path of every call | Recommended |
| B. Library inside each app | No extra server, but code changes everywhere and Python only | Rejected |
| C. Logging only | Simplest, but can't switch models or block releases | Rejected |

If Signalbox is down, LeadScout uses the offline rules it already has.

## 3. How it works

```
LeadScout ──┐                        ┌── Groq, main model
ForgeAI ────┼──▶ Signalbox gateway ──┼── Groq, backup model
PitchMirror ┘     │        │         └── fake model (tests only)
                  ▼        ▼
               Redis    PostgreSQL ◀── Dashboard (owner login)
              (limits)  (call records)

GitHub pull request ──▶ release check ──▶ pass or block
```

**A call, step by step**
1. The app sends an OpenAI style request with its own Signalbox key.
2. Signalbox checks the key, request size, allowed model, and the app's request, token and cost limits.
3. It calls the main model with a timeout.
4. On a timeout, a rate limit or a provider error, it tries the backup approved for that app. Bad requests are never retried.
5. After 5 failures in 60 seconds, that model is skipped for 30 seconds, then tested with one call.
6. It returns the reply and records the details in section 5.

**Release check.** Each app has labelled test cases. LeadScout has 12 today and will grow to about 50, with Maggie checking every label. The check compares accuracy with the last approved result and blocks the merge on a drop of more than 2 points in total, or 4 points in any one field, because the total can hide one broken field. Replies are cached by model, prompt and input, so unchanged cases cost nothing. It runs only when a prompt, model or scoring file changes, because Groq's docs list 100 requests a day per model and the live app shares that allowance.

**Dashboard.** Calls, estimated cost, speed (typical and slowest 5%), errors, switches and test history for each app. On a free plan, cost means "what this would cost at list price" and is labelled that way.

**Stack.** Python and FastAPI, PostgreSQL, Redis, React with TypeScript, Docker, GitHub Actions, then AWS.

## 4. Findings from inspecting LeadScout

Tested on a local copy with a fake model and invented data. The live site was not tested.

| Level | Finding | Evidence | Status |
|---|---|---|---|
| HIGH | The reply drafting call sends the lead's phone number and email to Groq. The privacy page says they are removed. | A fake lead's phone and email appeared in the second AI call | Fixed in LeadScout pull request 1 on 29 December 2026 |
| HIGH, only if an `ADMIN_EMAILS` address has no account yet | Signup doesn't verify email, so a stranger can register that address and become an admin | A new account with the listed email opened the admin user list | Fixed in LeadScout pull request 1 on 29 December 2026 |
| LOW | No limit per user or per day on AI use, so one account can use up the whole Groq allowance | Read in the code | Signalbox's app limits help; a per user limit belongs in LeadScout |

**Working well:** scrypt password hashing, hashed session tokens, account lockout, lead queries limited to the owner, a content security policy, and rate limits that held when the forwarded address was faked. A pattern search of all 7 commits found no leaked keys, and the locked Python packages had no known vulnerabilities.

**NOT TESTED:** the live deployment, frontend packages (no lockfile), ForgeAI and PitchMirror. Each app gets the same inspection before it connects.

## 5. Data inventory

| Data | Why | Where | Kept for | Who can see it |
|---|---|---|---|---|
| Call record: app, model, tokens, time, status, estimated cost, whether it switched | Monitoring | PostgreSQL | 30 days, then daily totals only | Owner |
| Message and reply text | Needed to complete the call | Memory only, sent to the approved provider | Never saved | No one |
| App keys | Identify the app | PostgreSQL, as a hash | Until revoked | Shown once when created |
| Provider keys | Call the model | Server environment | Until replaced | Server only |
| Owner email and password hash | Login | PostgreSQL | Until deleted | Owner |
| Authenticator salt and last code used | Second proof at sign in | PostgreSQL. The other half, `LOGIN_SECRET`, is only in the server's settings | Until replaced | Server only |
| Visitor address | Counting sign in tries | Redis | 60 seconds | Server only |
| Daily backup of the above, without sessions | Recovery | The server's `backups` folder | The newest 7 | Owner |
| Test cases | Release check | GitHub | With the project | Public, so invented data only |

A daily job deletes expired records. One command deletes everything belonging to an app.

**Provider rule.** Each app has a list of approved providers, and a call never switches outside it. Google's published Gemini API terms say not to send personal information to the free service, so free Gemini is allowed only for invented test data. LeadScout's backup will be a second Groq model. That covers a retired or rate limited model but not a full Groq outage, when LeadScout uses its offline rules.

## 6. Threat model

| Threat | Protection | Proof required |
|---|---|---|
| Stolen app key | Hashed, limited to one app, can be revoked, daily limits | A revoked key is refused |
| One app reading another's data | Every query checks the app on the server | Tests that swap IDs between apps |
| Personal details in logs | Text is never logged; provider errors are cleaned first | Plant a fake phone number, then search logs and database for it |
| Runaway cost or abuse | Limits on requests, tokens, size and daily cost. If Redis is down, calls are refused and the app uses its fallback | Tests with limits exceeded and Redis stopped |
| Forced calls to internal addresses | Provider addresses are fixed in server settings, redirects are off | Test that a request can't change the address |
| Prompt injection | Signalbox never acts on replies: no tools, no code, no database queries. Each app must still check its own output | Attack cases in the test set |
| Script injection in the dashboard | Text is escaped, strict content security policy | Test with script text in every field |
| Stolen login or forged request | Argon2id, secure cookies, CSRF tokens, lockout, expiring sessions, an authenticator code that works once and is required on a public server | Login and session tests |
| Visitor faking their address to dodge the sign in limit | Only the HTTPS server's exact address is believed, and it ignores what visitors claim | Eleven tries with made up addresses are still limited |
| Stolen backup | No sessions, app keys only as hashes, and no way to make authenticator codes from it | Codes made without `LOGIN_SECRET` are refused |
| Unsafe package or leaked key | Pinned versions, package and secret scans on every pull request | Scan results in GitHub |
| A pull request stealing keys | Pull requests from forks never receive secrets | Workflow review |

## 7. Applying the security standard

- **Applies now:** assessment, privacy, login and permissions, database, API, AI, frontend, supply chain, logging, testing.
- **Applies at the AWS step:** HTTPS, firewall rules, separate environments, backups with a tested restore, incident plan.
- **Doesn't apply:** file uploads and RAG, because Signalbox has neither.
- **References:** OWASP ASVS 5.0 and the OWASP Top 10 for LLM Applications 2026.
- **Rules:** nothing is marked done without a test or evidence. Anything unchecked is reported as NOT TESTED. No release with an open critical or high finding. We never claim it is fully secure or legally compliant.

Privacy and terms pages are drafts until someone qualified reviews them.

## 8. Build order

| Step | What gets built | Done when |
|---|---|---|
| 0 | LeadScout fixes | Phone and email never reach the model; admin signup gap closed |
| 1 | Gateway, app keys, limits, call records | LeadScout works through it and the privacy tests pass |
| 2 | Owner login and dashboard | Shows real LeadScout calls; permission tests pass |
| 3 | Automatic switching | Calls continue when the main model is made to fail |
| 4 | Release check | A deliberately worse prompt is blocked |
| 5 | AWS, load test, security audit report | Live over HTTPS with no open critical or high findings |
| 6 | ForgeAI, then PitchMirror | Each inspected, connected and measured |

PitchMirror sends images, so it needs image support added at step 6.

## 9. What we will measure

These are targets, not results. Only measured numbers go on the resume.

- Extra time added by Signalbox: under 50 ms for 95% of calls, using the fake model.
- Share of calls that still succeed while the main model is down.
- Accuracy on the labelled cases, before and after each change.
- Highest steady load on the chosen AWS server, using the fake model.
- Personal details found in logs or the database: zero.

## 10. Decisions made for you, change any of them

The name Signalbox (it was Nazar until 31 December 2026); 30 days of records; a drop of more than 2 points in total, or 4 in one field, blocks a merge; one owner login with no public signup; refusing calls when Redis is down.
