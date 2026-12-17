# shared/seed

Seed data for the Farms table (`docs/contracts.md` §1.1, §6).

## farms.json

Five demo farms. All fields from the Farms table, with `offset` 0, `paused` false and `language` "hi".

> **Before the demo, set every `chat_id` to the team's own Telegram test accounts.**
> The value `"REPLACE_WITH_TEST_CHAT_ID"` is a placeholder. Never put real farmers' chat ids in the repo.
> In the Farms table `chat_id` is a Number, so the seed loader must convert it.
> One way to find your chat id: send any message to the bot, then open `https://api.telegram.org/bot<token>/getUpdates` and read `message.chat.id`. Do not share or commit the bot token.

Notes:
- `lat`/`lon` are approximate farmland points near each town (4 decimals). Check them on a map before the demo.
- `name` is `null` for F-MZF-004 and F-JAI-005 (no names given yet).
- `livestock` was not specified for F-BAT-003, F-MZF-004 and F-JAI-005; it is set to `false` (so `LIVESTOCK_IN` is never offered to them).
- Sowing dates are in the 2025 rabi season, so crop stages are meaningful for a `DEMO_DATE` in winter 2025–26.
