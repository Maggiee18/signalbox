# Signalbox

A gateway that keeps AI apps reliable. It sits between an app and its AI model, records cost, speed and failures, switches to a backup model when one fails, and blocks code changes that make answers worse.

**Status:** steps 1 to 4 of 6 are built: the gateway, app keys, limits, call records, the owner login and dashboard, automatic switching and the release check, which has blocked its first worse prompt. Step 5 is built too: Signalbox runs on a public server, has passed a load test and had a security review by its builder, and the live LeadScout has used it since 31 December 2026. Step 6, ForgeAI and then PitchMirror, comes next.

![The dashboard with three apps: one healthy, one on its backup model and one failing](docs/dashboard.png)

The picture uses invented numbers.

- [Design](docs/design.md): how it works, threat model, data inventory and build order

## Start it

You need Docker Desktop. In this folder:

1. Copy `.env.example` to `.env`. Choose a `POSTGRES_PASSWORD` and add your Groq key.
2. Start Signalbox:

   ```
   docker compose up --build --detach
   ```

3. Open http://127.0.0.1:8080/readyz. It should say `"ready": true`.

## Open the dashboard

Make your login once. The password is typed hidden and needs at least 12 characters.

```
docker compose exec signalbox python -m signalbox.admin create-owner you@example.com
```

Then sign in at http://127.0.0.1:8080. There is no signup page, and the database refuses a second owner. Five wrong passwords lock the login for 15 minutes. If you are locked out or forget the password, run `set-password` the same way.

## Add an authenticator app

A 6 digit code from your phone, on top of the password. A public server refuses every sign in until this is set up. On your own computer it is optional.

1. Put 32 or more random letters and numbers in `.env` as `LOGIN_SECRET`, then run `docker compose up --detach`.
2. Run this, and type the key it shows into your phone's authenticator app:

   ```
   docker compose exec signalbox python -m signalbox.admin set-authenticator
   ```

Nothing is saved until you type a right code back. Each code works once. For a lost phone, run the same command on the server again: the old phone stops working and every browser is signed out.

The database doesn't hold the phone's secret. It is made from a random value in the database and `LOGIN_SECRET`, so a stolen backup can't make codes. If you change `LOGIN_SECRET`, set the app up again.

## Score the backup model

Do this before you connect LeadScout, because it needs to call Groq directly. Through Signalbox it fails: the backup model isn't open to direct calls, and the script makes more calls than the default limit of 10 a minute.

1. In LeadScout's `.env`, keep your own `GROQ_API_KEY`, leave out `LLM_BASE_URL`, and set:

   ```
   LLM_MODEL=openai/gpt-oss-20b
   EVAL_PAUSE=12
   ```

2. In LeadScout's folder, run `python scripts/eval_fewshot.py`. It scores the model on 12 labelled cases with at least 24 calls, so it takes about 5 minutes. Use the few shot score, because that is how LeadScout runs.
3. Remove both lines again. The next section also empties `GROQ_API_KEY`.

## Connect LeadScout

Add the app, then make its key. The key is shown once.

```
docker compose exec signalbox python -m signalbox.admin create-app leadscout --model openai/gpt-oss-120b
docker compose exec signalbox python -m signalbox.admin create-key leadscout
```

In LeadScout's `.env`:

```
LLM_API_KEY=the Signalbox key
LLM_BASE_URL=http://127.0.0.1:8080/v1
LLM_MAX_RETRIES=0
GROQ_API_KEY=
```

Empty `GROQ_API_KEY` there and restart LeadScout. If that line still holds your Groq key, LeadScout sends it to Signalbox instead of the Signalbox key and shows "The AI API key was rejected".

New apps get 10 requests a minute, 100 requests, 200,000 tokens and $1 a day. Change them with `set-limits`. A day starts at midnight in India, for the limits and the charts alike. That is set in one place, `signalbox/days.py`.

## Choose a backup model

Signalbox never switches until you approve a backup for that app.

If you are happy with its score from "Score the backup model", approve it:

```
docker compose exec signalbox python -m signalbox.admin set-backup leadscout openai/gpt-oss-20b
```

| What goes wrong with the main model | What Signalbox does |
|---|---|
| Too slow, unreachable, rate limited, an error, or an unreadable reply | Tries the backup once |
| The model was retired | Tries the backup, and the dashboard says so |
| The request itself is refused | Returns the error, because it would fail anywhere |
| Signalbox's provider key is rejected | Returns the error, because the backup uses the same key |

The main model gets 10 seconds, and the backup gets 7 plus whatever the main model didn't use. After 5 failures in 60 seconds a model is skipped for 30 seconds, then one call tests it. If both models are failing, the main one is still tried.

Both models are on Groq, so this doesn't cover a full Groq outage. LeadScout then uses its offline rules.

To see what a retired model really returns, make one small real call:

```
docker compose exec signalbox python -m signalbox.admin check-model llama-3.3-70b-versatile
```

## The release check

`release_check/check.py` blocks a pull request that makes an app's answers worse. It is one file that needs only Python, and each app keeps a copy of it in its own `release_check` folder.

It asks the changed app every labelled test case, then compares the score with the one approved on the main branch. A drop of more than 2 points in total, or 4 points in any one field, blocks the merge.

| Rule | Why |
|---|---|
| The cases, right answers and score to beat come from main | A change can't lower its own bar |
| Replies are saved and reused while the model, prompt and message stay the same | An unrelated change makes no calls to Groq |
| If the model can't be asked, the check doesn't pass | An outage or missing key never counts as good answers |
| Pull requests from forks get no key | A stranger's code can't steal it |

The saved replies are answers to invented messages, so they are safe to keep in a public repository. Real messages and replies are still never saved.

Run these in the app's folder:

| Command | What it does |
|---|---|
| `python release_check/check.py approve` | Saves today's score as the one to beat. It refuses until a person has checked every label |
| `python release_check/check.py noise --first 12` | Asks 12 cases three times to see how much the score moves on its own |
| `python release_check/check.py check --base ../main` | Checks this version against a copy of main |

If a worse score is the right choice, such as when the old model is retired, approve it in a pull request of its own first. The lower score is then a decision you can see.

**What it can't do:** it scores how well facts are read, not the drafted reply. Someone who can push to the repository could also edit the workflow or `release_check/app.py`, so read any change to those files yourself.

## Owner commands

Each one starts with `docker compose exec signalbox python -m signalbox.admin`.

| Command | What it does |
|---|---|
| `list` | Shows apps and the start of each key |
| `set-limits leadscout --requests-per-day 200` | Changes a limit from the next call |
| `set-models leadscout --model openai/gpt-oss-120b` | Replaces the models the app may ask for |
| `set-backup leadscout openai/gpt-oss-20b` | Approves a backup, or removes it with `none` |
| `check-model openai/gpt-oss-20b` | Makes one small real call and shows how it fails |
| `revoke-key sbx_abc123` | Turns a key off from the next call |
| `delete-app leadscout --confirm leadscout` | Deletes the app and everything kept about it |
| `create-owner you@example.com` | Makes the one dashboard login |
| `set-password` | Changes the password, unlocks the login and signs out every browser |
| `clean-up` | Runs the daily cleanup now |

## Try it without Groq

Set `FAKE_BASE_URL=http://fake:9000/v1` in `.env`, start with `docker compose --profile trial up --build --detach`, and approve `fake/ok` for an app. Other fake models fail on purpose, such as `fake/slow` and `fake/broken`.

## Tests

```
docker compose run --rm --build test
```

They run on real PostgreSQL and Redis, with the fake provider in place of Groq. The build also runs the dashboard's own tests and stops if one fails.

To work on the dashboard itself, start Signalbox, then in the `dashboard` folder run `npm ci` and `npm run dev`.

## Measured

| What | Result | How |
|---|---|---|
| Time Signalbox adds, 95% of calls | under 9.0 ms (target 50 ms) | 1,000 calls one at a time with the fake provider, on a 4 processor Linux machine. [Saved result](docs/measurements/2026-12-29-added-time.json) |
| Time Signalbox adds with a backup approved, 95% of calls | under 10.1 ms (target 50 ms) | The same test. [Saved result](docs/measurements/2026-12-29-added-time-with-backup.json) |
| Calls that succeed while the main model is down | 400 of 400 with a backup, 0 of 20 without | Four kinds of failure, five calls at a time, with fake models. [Saved result](docs/measurements/2026-12-29-switching.json) |
| Highest load held for 10 minutes on the public server | 60 calls a second: 36,000 calls, none failed, 95% under 38.8 ms (target 50 ms) | Fake model that answers at once, on the 2 processor, 2 GB server. At 80 a second none failed, but 95% took up to 675 ms. The processor was 55% busy at 60 a second, above the 20% this server can use all day. The highest rate tried within 20% was 10 a second, for 30 seconds. [Saved result](docs/measurements/2026-12-31-load-test.json) |
| Backup model's answers, `openai/gpt-oss-20b` | 82 of 84 fields correct (97.6%) | LeadScout's 12 labelled cases with few shot examples, run once straight against Groq. [Saved result](docs/measurements/2026-12-29-backup-model-score.json) |
| Main model's answers, `openai/gpt-oss-120b` | 349 of 350 fields correct (99.7%) | The release check's 50 labelled, invented messages, run once straight against Groq. The miss is a message that tricked the model into a false budget. [Saved result](docs/measurements/2026-12-30-release-check-score.json) |
| How much that score moves on its own | 1.2 points | 12 of those messages, three rounds. [Saved result](docs/measurements/2026-12-30-release-check-score.json) |
| A deliberately worse prompt, asked to count months as weeks | 343 of 350 (98.0%), with 7 timelines wrong | Run by GitHub on a LeadScout pull request. The first rule, 2 points in total, **let it through**. The rule for one field was added because of it, and GitHub then blocked the same change. [Saved result](docs/measurements/2026-12-31-worse-prompt.json) |

To repeat the speed test, start Signalbox the way "Try it without Groq" describes, then make an app with high limits and a key for it:

```
docker compose exec signalbox python -m signalbox.admin create-app speed-test --model fake/ok --requests-per-minute 900000 --requests-per-day 900000 --tokens-per-day 900000000 --cost-per-day-usd 9999
docker compose exec signalbox python -m signalbox.admin create-key speed-test
docker compose build test
docker run --rm --network signalbox_outside -e SIGNALBOX_KEY=the_key signalbox-test python scripts/measure_added_time.py --signalbox http://signalbox:8080/v1 --fake http://fake:9000/v1
```

For the switching test, make two apps the same way with `--model fake/broken --model fake/rate-limited --model fake/retired --model fake/slow`, and run `set-backup` with `fake/backup` on one of them. Then:

```
docker run --rm --network signalbox_outside -e KEY_WITH_BACKUP=key_one -e KEY_WITHOUT_BACKUP=key_two signalbox-test python scripts/measure_switching.py --signalbox http://signalbox:8080/v1
```

For the highest steady load, run this on a Linux server. It takes about 20 minutes, uses a separate copy with the fake model and an empty database, opens no port, and removes the copy at the end:

```
sudo scripts/load_test.sh
```

The program that sends the calls shares the server's processors, so the result is a little lower than Signalbox alone could do. It covers Signalbox, PostgreSQL and Redis, but not HTTPS or the real provider's speed. Cloud servers often allow short bursts above their steady processor share, so the result also gives the highest rate that stayed within 20%, the steady share of the server this project uses.

## Tried with real Groq

On 29 December 2026, on a Windows laptop:

- `openai/gpt-oss-120b` answered through Signalbox, both to a direct call and to a local LeadScout scoring a lead.
- The retired `llama-3.3-70b-versatile` returned HTTP 404 with the code `model_not_found`. Signalbox reads that as a retired model and would switch.

On 30 December 2026 the dashboard showed real calls from that local LeadScout, with their speed, tokens and cost.

## Run it on a public server

The same Docker setup, plus `docker-compose.live.yml`. That file adds [Caddy](https://caddyserver.com) for HTTPS, closes every other way in, turns on the strict settings and makes a backup every day. It isn't tied to one hosting company.

1. Point a domain name at the server, open only ports 80 and 443 to everyone, and allow SSH from your own address only. Use IPv4 only: with IPv6, Docker can hide the visitor's real address.
2. As the server's first user, clone this repository and run `mkdir backups`.
3. In `.env`, set `POSTGRES_PASSWORD`, `GROQ_API_KEY`, `LOGIN_SECRET`, `DOMAIN`, and this line:

   ```
   COMPOSE_FILE=docker-compose.yml:docker-compose.live.yml
   ```

4. Run `docker compose up --build --detach`, then `create-owner` and `set-authenticator`.

| Backups | |
|---|---|
| Made | Every day, in `backups`. The newest 7 are kept, so a deleted call record can live up to a week longer there |
| Left out | Sign in sessions, and today's limit counters, which restart from zero |
| Copy one off the server | From your laptop: `scp you@server:signalbox/backups/FILE .` |
| Restore | `docker compose stop signalbox daily-clean-up`, then `docker compose run --rm backup restore FILE`, then `docker compose up --detach` |

A restore works completely or changes nothing. A backup holds your email and password hash, so keep copies private.

To check the running server, which changes nothing: `sudo scripts/audit_server.sh`. See the [security audit](docs/security-audit.md) and the [incident plan](docs/incident-plan.md).

To check all of this on your own computer, on Linux or in GitHub's checks: `docker compose build signalbox && scripts/check_live.sh`.

## NOT TESTED

- How much a single field's score moves on its own. The noise was measured on 12 of the 50 cases, and only for the total.
- A real switch to the backup. Switching was tested with fake models only.
- The two models on the same labelled cases. They were scored on different sets, so the results above don't compare them.
- An outside security review of the login. The live server's HTTPS, closed ports and sign in were checked by its owner on 31 December 2026.
- Heavy load for longer than 10 minutes, or through HTTPS. The load test calls Signalbox directly on the server.
