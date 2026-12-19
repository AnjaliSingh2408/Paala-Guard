# Contributions

This table is based on the git history of this repository (`git log --all`, non-merge commits up to `8d9a712`, 19 Dec 2026). Git author names and emails do not always match, because the local git settings differed between commits, so commits are grouped by the git author **name**. Email addresses are left out on purpose. Please check and correct this table before submission if a name belongs to a different person.

| Role | Git author name | What they built (from commit history) | What they did outside code |
|--------|--------|-----------------|----------------------------|
| P1 – Agent lead | Anjali Singh | Repo skeleton and team roles; shared contracts (`docs/contracts.md`); seed farms and demo-night finder; rule score, crop calendar and state; advice library and Hindi strings; agent API with internal-key auth; LangGraph evening graph with Bedrock fallback and one warning per night; WARN branch, guard and Bedrock Guardrails; agent deployment on Lambda; morning follow-up, learning and sign-up; backtest against the ERA5 reanalysis proxy; more agent tests; agent README note on `seed_tables` | TODO: fill in by the team |
| P2 – AWS backend lead | Anjali060111 / Anjali06011 | AWS account safety and setup notes; SAM tables, bucket, secrets and auth; n8n on Lightsail with Caddy HTTPS; Telegram webhook → SQS → n8n; `/voice/speak` (Polly + ffmpeg); `/voice/listen` (Transcribe); schedules and dashboard APIs; 10:00 second ask, agent write access, skip onboarding farms, `seed_tables` fix; `/simulate/evening`, `/simulate/reply` and `reset_demo.py`; CloudWatch alarms and 17:30 admin summary; SAM template review and deploy README. Also the Day 1–2 fixes (PR #22: `demo.json`, `infra/template.yaml` merge conflicts, dashboard default date, `DEMO_DATE` in `/agent/morning` and `/agent/resume`) | TODO: fill in by the team |
| P3 – Frontend and n8n lead | Aanchalkanwar | React app scaffold with mock data; n8n WF1 inbound, WF2 evening run (including `farm_ids`) and WF3 morning follow-up with WF1 resume; farm map and Why panel; Cognito sign-in; storing crop stage, sensitivity and offset on each run (agent); backtest page; demo control and backtest chart; WF4 error alerts; dashboard on the real APIs with Amplify Auth; n8n README notes | TODO: fill in by the team |

Notes:
- Almost every pull request on GitHub was opened from the `AnjaliSingh2408` account (the repository owner), so the PR author does not show who wrote each change. The table uses the commit authors instead.
- The Day 1–2 fix commits in PR #22 were made with the `Anjali060111` git identity by an AI coding assistant at the team's request.
- TODO: record who did the non-code work (testing, writeup, architecture diagram, demo video).
