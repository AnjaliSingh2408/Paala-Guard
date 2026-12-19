# Paala Guard: demo video script (under 3:00)

About 380 words of narration at a calm pace (~140 words a minute). **Narration** is what you say; *On screen* is what the viewer sees.

## Honesty rules for this video

- **No actors or AI voices as farmers.** Every Telegram chat in the video is a **team member's test account**, labelled on screen.
  - The seed farms (Ramesh, Sunita, Gurpreet and the two unnamed ones) are **fictional demo farms**. Say so on screen.
  - The only AI voice is Paala Guard's own warning (Amazon Polly), and it is labelled as such.
- **Real people only with permission.** Name a real farmer, KVK officer or advisor only if they agreed, ideally in writing. TODO: the repo has no record of conversations with real farmers or experts. If there were none, don't imply any. If there were, add one line in segment 1 with their permission.
- **The evening is a replay of a real past night.** The demo night is 11 January 2026 (`shared/seed/demo.json`), chosen from data, and the forecast is historical. Say "replay", never "tonight".
- **The backtest truth is a reanalysis proxy, not field observations.** Keep that label visible.

## Before recording (checklist)

- [ ] Record between **07:00 and 21:00 IST**. During quiet hours the agent holds its messages.
- [ ] `python scripts/reset_demo.py` (type `RESET`), so the warnings for 11 Jan can be sent again.
- [ ] The seed farms have the team's **test** chat ids. Check that F-HIS-002's test chat is open in Telegram Desktop.
- [ ] Upload the backtest so the dashboard shows it: `python scripts/run_backtest.py` (Agra), or the district you will show.
- [ ] Dashboard signed in, browser zoom 125 %, notifications off, no secrets or chat ids on screen (the dashboard never shows chat ids).
- [ ] For segment 2, a fresh test account that has never messaged the bot.

---

## 0:00–0:25 · The problem

*On screen:* title card "Paala Guard (पाला = frost)". A plain map of north India with the five demo districts (Agra, Hisar, Bathinda, Muzaffarpur, Jaipur). Text: "Winter crops: potato · mustard · chickpea".

**Narration:**
> On clear, calm winter nights in north India, frost, *paala*, damages potato, mustard and chickpea. A district forecast doesn't say whether *your* crop, at *its* stage, is at risk tonight. Paala Guard is an AI agent that sends one short Hindi warning, only to the farms that need it.

## 0:25–0:45 · Sign-up

*On screen:* Telegram Desktop, label in the corner: **"Team member's test account"**. Speed up the typing (2×) if needed.
1. Send "namaste" → welcome + "send your farm's location".
2. Share a location.
3. Crop question → type "sarson" (mustard).
4. Sowing date → type "around 25 October" → the bot reads back "बुवाई की तारीख: 25 अक्टूबर 2026। क्या यह सही है?" → tap **हाँ**.
5. Irrigation → **नहीं** → "your farm is added".

**Narration:**
> Signing up takes four answers in the chat: location, crop, sowing date and irrigation. The agent reads the date back to confirm it. That sowing date tells the agent the crop's growth stage, and so how sensitive it is to frost.

## 0:45–1:35 · Evening replay of the demo night (11 Jan 2026)

*On screen:*
1. Dashboard → **Demo control**. Date `2026-01-11`. Caption: **"Replay of a real past night: 11 Jan 2026 (historical forecast)"**.
2. Click **Run evening for this date** → "Accepted (202)" → the five farms fill in on the map within about a minute. Caption: "Fictional demo farms":
   - Hisar (mustard): **WARN 8.0** (red)
   - Agra: WATCH 4.0
   - Muzaffarpur: WATCH 5.0
   - Jaipur: WATCH 4.0
   - Bathinda (wheat): NONE 2.1
3. Cut to Telegram (F-HIS-002's test chat): the voice note arrives, then the Hindi text with the **ठीक है, कर लेंगे** and **और जानकारी** buttons. Play 5–6 s of the voice note. Caption: **"Voice: Amazon Polly (AI), Hindi"**.
4. Dashboard → Hisar farm → **Why** panel. Highlight:
   - the rule points: min 2 °C, soil 0 °C, calm wind, small dew gap
   - the formula: 8 points × 1.0 + offset 0 = **8.0**
   - the advice: smoke on the north and west edges (no irrigation advice: this farm has none)

**Narration:**
> Every evening at 4:30, the agent checks each farm. Here we replay a real past night, 11 January 2026. Only one farm crosses the warning line: mustard in Hisar, at its most sensitive stage. Agra and Jaipur are on watch, and wheat in Bathinda is safe, because wheat tolerates light frost.
>
> The farmer gets a Hindi voice note and a text with two buttons. The voice is Amazon Polly.
>
> The Why panel shows how it decided: a 2-degree minimum, frozen soil, calm wind and a small dew gap make 8 points, times the crop's sensitivity. The advice is fixed and sourced, and only what fits this farm: there is no irrigation advice, because this farm can't irrigate.

## 1:35–2:05 · Learning from the farmer

*On screen:* Demo control → **Farmer reply**. Caption: **"Simulated reply from the Demo control page, not a real farmer"**.
1. Farm: Agra (WATCH that night), reply **Frost: yes** → **Send reply**.
2. The answer appears: "माफ़ कीजिए, आपको पहले चेतावनी मिलनी चाहिए थी…" ("sorry, you should have been warned earlier") + "क्या आपने बचाव का कोई उपाय किया?" with हाँ / नहीं buttons. Offset shows **0 → 1 (learned)**.
3. Reply **Acted: no** → "thank you".
4. Optional: open Agra's Why panel → **History** shows "frost observed: Yes".

**Narration:**
> The next morning the agent asks each farm on watch whether frost came. Here we play the farmer's answer. Agra was only on watch, but frost came. The agent apologises and moves Agra's warning line one point earlier. Three false warnings in a row would move it back. Each farm's threshold learns from its own reports.

## 2:05–2:30 · Backtest, with its truth label

*On screen:* Dashboard → **Backtest**.
- Zoom on the banner "**Truth: reanalysis proxy, not field observations**".
- Then the four big numbers for Agra, Dec 2025–Feb 2026: Caught 0, Missed 0, False alarms 0, Quiet 90.
- Then the chart with the WARN line at 7.
- Caption: "Hisar, same winter: 2 false alarms; one is our demo night (ERA5 3.8 °C)".

**Narration:**
> We replayed four winters in five districts against ERA5 reanalysis: a proxy, not frost seen on fields. No night dropped to 2 degrees, so there was nothing to catch or miss, and only six warnings in 1,805 district-nights. Even our demo night counts as a false alarm by this proxy. That's why we need field reports next.

## 2:30–3:00 · AWS, safety, what's next

*On screen:* `docs/architecture.png`, slowly zooming across:
- Telegram → API Gateway → SQS → n8n
- Scheduler
- agent Lambda (LangGraph, Bedrock, Guardrails)
- Polly / Transcribe
- DynamoDB, S3, Secrets Manager
- Cognito + Amplify
- CloudWatch + SNS

End card: "Telegram now · WhatsApp next", and the repo link.

**Narration:**
> It runs on AWS: a LangGraph agent on Lambda with Bedrock and Guardrails, Polly and Transcribe for Hindi voice, DynamoDB, EventBridge, and Cognito with Amplify.
>
> It never gives chemical advice; spray questions go to the local KVK. Messages use fixed Hindi text, checked before sending, and if the weather or the AI fails, simple rules take over.
>
> Telegram now. WhatsApp next.

---

Timing check: segment narration ≈ 49 / 41 / 117 / 56 / 57 / 61 words (about 2:45 at 140 words a minute). Rehearse once with a stopwatch, and trim the Why-panel lines first if you run long.
