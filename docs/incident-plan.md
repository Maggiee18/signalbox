# Incident plan

What to do when something goes wrong. Run server commands from `~/signalbox`.

## First, in every case

1. **Write down the time** and what you saw.
2. **Stop the harm** with the table below. Stopping Signalbox is always safe, because LeadScout falls back to its own offline rules.
3. **Keep the evidence** before you change more: `sudo docker compose logs --timestamps > ~/incident.txt`. Logs hold no message text or keys.
4. **Fix the cause**, then run `sudo scripts/audit_server.sh`.
5. **Write what happened**, why, and what will stop it next time.

## What to do

| What happened | Do this first | Then |
|---|---|---|
| An app key leaked | Dashboard, open the app, revoke the key | Make a new key and put it in the app's settings. Look for calls you don't recognise |
| The Groq key leaked | Delete it at [Groq](https://console.groq.com/keys) | Put a new one in `.env`, then `sudo docker compose up --detach` |
| Someone else may be signed in | `sudo docker compose exec signalbox python -m signalbox.admin set-password`, which signs out every browser | Run `set-authenticator` too, and revoke any key you didn't make |
| The phone is lost | Run `set-authenticator` on the server | Nothing else. The old phone stops working |
| The server may be broken into | In Lightsail, delete the HTTP and HTTPS firewall rules. Take a snapshot as evidence | Treat every secret as stolen: replace the Groq key, app keys, password and `LOGIN_SECRET`. Build a new server and restore a backup made before the break in |
| The web address points somewhere else | Take Signalbox out of LeadScout's settings | Secure the DuckDNS account, replace its token, point it back, then replace the app keys and the password |
| Signalbox is down | `sudo docker compose ps`, then `sudo docker compose up --detach` | Read the logs. If the server is gone, make a new one and restore the newest backup |
| Data is damaged | `sudo docker compose stop signalbox daily-clean-up` | `sudo docker compose run --rm backup restore FILE`, then `sudo docker compose up --detach` |
| Costs jump | Revoke the app's key | Lower its limits with `set-limits`, then find out which app called and why |

If people's personal details may have been seen by someone else, get qualified advice quickly about who must be told and by when. Indian and other privacy laws can set deadlines.

## Undo the LeadScout connection

On Render, in LeadScout's **Environment** page: rename `GROQ_API_KEY_OFF` back to `GROQ_API_KEY`, delete `LLM_BASE_URL` and `LLM_MAX_RETRIES`, then save and deploy. LeadScout then calls Groq directly, as it did before.

## Practise it

Restoring a backup is tested by `scripts/check_live.sh`. The rest of this plan is NOT TESTED until someone walks through it once.
