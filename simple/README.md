# Paala Guard – simple version (laptop only)

A cut-down Paala Guard that runs on one laptop with **no AWS deploy, no n8n, no Cognito and no Telegram**:

- Farmers **sign up and log in** with name, email, password, farm address, crop and sowing date.
- The farm is shown **on a map** (OpenStreetMap) when signing up (**Show on map**) and on the dashboard.
- **Six languages:** English, हिन्दी, বাংলা, ਪੰਜਾਬੀ, தமிழ், ગુજરાતી. The farmer picks one at sign-up (or later, from the top bar). After that, every page, the warning, the summary and the email are in that language.
- Each check shows a **summary** with a **🔊 Listen** button that reads it out loud in that language.
- **Next 7 nights:** a strip coloured Safe / Watch / Frost warning for the coming week. It is an outlook only: no email is sent and nothing is saved, so the evening check is still the only thing that warns (one per night).
- **Weather for the night:** each check shows the lowest air and soil temperature, cloud cover, wind and the dew-point gap.
- **🔊 Listen to the warning:** the warning itself can be read out loud too, not only the summary.
- **Edit my farm:** change the name, address (with the map), crop, sowing date, irrigation and livestock.
- **Send me a test email:** proves the email setup works without waiting for a frost night.
- **Check for frost** for tonight or any past night (for example `2026-01-11`, the demo night).
- If the night is **WARN**, the Hindi warning is **emailed** through Gmail.
- An **automatic check runs every day at 16:30 IST** for every farmer, while the app is running.

The frost decision is the agent's own evening graph (`agent/paalaguard/graphs/evening.py`), unchanged:
- the same rules and crop sensitivity
- non-chemical advice only, and the chemical-word guard
- the fixed Hindi text from `shared/strings_hi.json`
- at most one warning per farm per night
- weather failure → the fixed `fallback_weather` text

Without Bedrock settings it runs rules-only.

Data lives in `simple/paalaguard.db` (SQLite, git-ignored). Passwords are stored hashed (PBKDF2), never in plain text.

## Run it (Windows, PowerShell)

From the project folder:
```powershell
pip install -r simple\requirements.txt
copy simple\.env.example simple\.env      # then edit simple\.env (Gmail, below)
python simple\app.py
```
Open **http://localhost:8000**, sign up, pick `2026-01-11` for the night and press **Check for frost**.

## Gmail setup (for real emails)

1. On the Gmail account that will send the alerts, turn on **2-Step Verification**: myaccount.google.com → Security.
2. Create an **App password** (search for "App passwords" in your Google Account), named `Paala Guard`. Copy the 16 letters.
3. Put both in `simple\.env`:
   ```
   GMAIL_ADDRESS=yourname@gmail.com
   GMAIL_APP_PASSWORD=abcd efgh ijkl mnop
   ```
4. Restart the app. The start-up line should say `Email: Gmail ready`.

The app sends through `smtp.gmail.com` on port 465 (SSL). Without Gmail set up, the app still works: the warning shows on the page and the email is logged as "not sent". The next check of that night tries again.

## AI model check

The AI summary tries **Amazon Bedrock** first, then **Google Gemini** as a fallback (when `GEMINI_API_KEY` is set), then the fixed summary. Every AI text passes the same safety checks, whichever model wrote it. The page labels it **✨ AI summary · Bedrock** or **· Gemini**. Only the weather facts and the chosen advice are sent, never the farmer's name or email. The model writes `FARMER` and the app puts the name in. The agent's frost decision itself never uses Gemini: there the rules decide, and only Bedrock may raise the risk.

**The agent's own AI steps use the same fallback.** These are the risk review and the advice choice. When Bedrock refuses, they go to Gemini through the agent's `BEDROCK_FALLBACK_MODEL_ID` slot; this is set up in `simple/agent_ai.py`, and the agent code is unchanged. The agent's limits hold for any model:
- the AI can only **raise** the rule risk;
- it can only pick advice IDs from the farm's allowed, non-chemical list;
- only crop, stage and the rule reasons are sent.

**🧠 How the agent decided:** under every check, a panel lists each step of the agent. It shows the farm, the weather, the rule score, the AI review with its reasoning, the advice chosen, the safety check, the decision and the summary. Each step is tagged **✨ AI** (with Bedrock or Gemini) or **⚙️ Rules**.

Gemini key (free): aistudio.google.com → **Get API key** → put it in `simple\.env` as `GEMINI_API_KEY=`.

```powershell
python simple\bedrock_check.py
```
It prints the region and model ID the app uses, your AWS user, and either the model's answer or AWS's exact error with what to do. `AWS_REGION` in `simple\.env` must be the region where model access is enabled, and the model ID must exist there (for example an `apac.` ID in ap-southeast-2).

## Email troubleshooting

```powershell
python simple\mailer.py                          # connect and log in (sends nothing)
python simple\mailer.py --to you@example.com     # also sends one test email
```

| What it says | What to do |
|---|---|
| `SMTPAuthenticationError 535` / `534` | Use an **app password**, not the Gmail password, and turn on 2-Step Verification. Check `GMAIL_ADDRESS` is the same account. |
| `connect` fails or times out | Port 465 is blocked on this network or by an antivirus mail shield. Try a phone hotspot. |
| `send sent` but nothing arrives | Check Spam and Promotions. |

## Farm address

Paste either of these into **Farm address**:
- **Coordinates (most exact):** in Google Maps, right-click the field and click the numbers at the top of the menu (for example `29.1492, 75.7217`) to copy them.
- **An address** copied from Google Maps. It is looked up with OpenStreetMap: first in full, then without its first parts, then by town name. If it isn't found, shorten it to `village, district, state`.

Press **Show on map** to check the pin before you sign up.

The **Use my current location** button is commented out for the video recording. It is marked
`CURRENT LOCATION` in `simple/app.py` (in one `<!-- … -->` comment and one `/* … */` comment); remove those marks to bring it back.

## Check every farmer at once

This runs the same check the 16:30 schedule does:
```powershell
python simple\app.py check-all                    # tonight
python simple\app.py check-all --date 2026-01-11  # a past night
```

## Languages, summary and read-aloud

**Where the text lives**
- Hindi page text is in the `_simple` section of `shared/strings_hi.json`. The agent's own Hindi keys are unchanged.
- The other languages are in `shared/strings_en.json`, `strings_bn.json`, `strings_pa.json`, `strings_ta.json` and `strings_gu.json`, with the same keys.
- The code uses keys only.
- ⚠️ The Bengali, Punjabi, Tamil and Gujarati text was machine-written. Have a native speaker check it before real farmers use it.

**The warning**
- For Hindi farmers, the warning is the agent's own checked `message_hi`.
- For other languages, the same sentences the agent chose (intro + advice) come from that language's file.

**The summary**
- With `BEDROCK_MODEL_ID` set in `simple\.env`, it is an **✨ AI summary** written by Bedrock in the farmer's language. Bedrock gets only the night's facts and the advice the agent already chose.
- Before the AI summary is shown, it must pass these checks; if it fails any of them, or Bedrock fails, the fixed summary is shown instead:
  - the chemical-word check (every language's `chemical_words`)
  - a dose check (numbers with ml, g, litre and so on)
  - Bedrock Guardrails, when `GUARDRAIL_ID` is set
- Without Bedrock, the fixed summary (labelled "Summary") is used.

**Read out loud**
- It uses the browser's built-in voices, so there is no key and no cost.
- **Microsoft Edge** on Windows has the most Indian-language voices; use it for recording.
- If a language has no voice, the page says so. You can add voices in Windows Settings → Time & language → Speech.

## Rules kept from the full version

| Rule | How it applies here |
|---|---|
| Quiet hours 9 PM – 7 AM | Hold the 16:30 schedule and `check-all` (both agent-started). A farmer's own button press is a reply, so it is always answered. |
| One warning per night | One warning per farm per night. If the email fails, the night is not marked sent, so a retry is possible. |
| Advice | Non-chemical only. |

## Tests

```powershell
python -m pytest -q simple\tests
```

## What this version leaves out

Compared with the full version (`infra/`, `n8n/`, `web/`), this version has none of the following:
- Telegram messages, voice notes, and voice replies
- the morning follow-up question and learning from it
- the team dashboard and Demo Control
- Cognito
- the AWS schedules and alarms

It does not change `docs/contracts.md`.
