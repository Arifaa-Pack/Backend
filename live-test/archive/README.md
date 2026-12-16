# Archived test stack and scripts (kept for history, 16 Dec)

Since 16 Dec (#315) the product is tested **as it runs on the server**: the root `docker-compose.yml`, the same
image, only `.env` differs (`live-test/local-stack.env.example`, guide `live-test/RUN_FROM_SCRATCH.md`).

The files here belonged to the earlier test stack (`live.yml`, project `kxlive` / `kxuser`), which put test code in
the product's path: an AI proxy that sent Claude calls to Groq / Gemini, a "fakes" container standing in for
WhatsApp, calls, SES, Telegram and storage, and a mail bridge. They are kept so the earlier reports can be read
against the scripts that produced them; they do not run against the new stack without changes.

- `compose/`: the old stack (`live.yml`) and its add-ons (Claude, Telegram, frontends, debug). Every setting they
  held is now a line in `.env`.
- `scripts/`: dated one-off checks (2-5 Dec), load-test tooling, and the scripted Telegram buyer and the Telegram
  forwarder (replaced by the real bot through a tunnel, `live-test/scripts/telegram_tunnel.ps1`).

The AI proxy (`llm_proxy.py`) and the mail bridge (`imap_bridge.py`) were removed; they remain in git history.
