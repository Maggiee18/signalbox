# Security audit of Signalbox

31 December 2026. A self review by the builder, with Claude, against the threat model in [design.md](design.md). It isn't an outside review, and it doesn't claim Signalbox is fully secure.

**Result:** no critical or high findings are known. Four medium findings are open, and each needs an action by the owner. The live server check is NOT TESTED until its result is added below.

## Findings

| Level | Finding | What to do | Status |
|---|---|---|---|
| MEDIUM | Ubuntu installs its own security fixes, but a kernel fix needs a restart, and Docker and the app's packages aren't covered. On the day the server was made, it had a critical network flaw (CVE-2026-98432) until it was updated and restarted | Turn on automatic restarts at night. Update Docker, Ubuntu and Signalbox's packages once a month | Open. The kernel flaw is fixed |
| MEDIUM | Every backup is on the same server. If the server or the AWS account is lost, so are the backups. The AWS free plan ends by 5 May 2027 | Turn on daily snapshots, and copy one backup to the laptop each week | Open |
| MEDIUM | Whoever controls the AWS, GitHub or DuckDNS account can take over the server, the code or the web address | Two step sign in on AWS, GitHub, and the account used for DuckDNS | Open, not confirmed |
| MEDIUM, before LeadScout connects | LeadScout's privacy page names Groq but not Signalbox or its server in Sydney, which lead text will pass through. Signalbox doesn't save the text | Update the page before the switch | Open |
| LOW | Five wrong tries made the sign in answer "locked", but only for the real owner's email, so a stranger could find out which email is right | One answer for every wrong try and for a locked login | Fixed, with a test that failed first |
| LOW | A stranger who knows the owner's email can keep the sign in locked. App calls keep working | Accepted. Running `set-password` on the server unlocks it | Accepted |
| LOW | No limit for each address on wrong app keys, and no memory limit for each container. A flood could slow or stop Signalbox | Accepted while traffic is small. Keys are 256 random bits, so guessing isn't realistic, and LeadScout falls back to its own rules | Accepted |
| LOW | Redis has no password, and base images are pinned by version, not by exact content | Accepted. Redis is on a network with no way in or out | Accepted |

## Threats and proof

Each row has tests in the `tests` folder that run on every push, with real PostgreSQL and Redis.

| Threat | Proof |
|---|---|
| Stolen app key | A revoked key stops at once, only hashes are stored, and daily limits hold for calls sent together |
| One app reading another's data | Swapping apps and keys is refused, and every dashboard route needs the owner |
| Personal details in logs | Planted details and keys are searched for in the logs and every table |
| Runaway cost | Limits hold for 20 calls sent at once, and calls are refused when Redis is down |
| Forced calls to internal addresses | Unknown fields are refused, and redirects aren't followed |
| Prompt injection | Signalbox never acts on a reply. LeadScout's release check has attack cases, and one of them (case 48) still fools the model about a budget without changing the lead's score |
| Script injection in the dashboard | Script text is sent as data, and the page rules allow only our own script files |
| Stolen login or forged request | Lockout, a code that works once, expiring sessions, CSRF token and origin checks |
| Visitor faking their address | Made up addresses don't dodge the limit, tested with the real Caddy setup |
| Stolen backup | Sessions are left out, and codes can't be made without `LOGIN_SECRET` |
| Unsafe package or leaked key | GitHub checks packages and every commit. Both were clean on 31 December 2026 |

## The live server

`sudo scripts/audit_server.sh` checks the running server and changes nothing. It covers HTTPS, page rules, open ports, SSH, file permissions, logs, backups and updates.

Result: NOT TESTED yet.

## NOT TESTED

- An outside security review or a professional attack test.
- A flood of traffic.
- The Lightsail and AWS account settings, which only the owner can see.
