# AUDACITY QUANT — private live-data paper trading terminal

**This is a runnable engineering MVP, not an institutional-grade or profitable trading system.** Paper execution only, by construction: the adapter has no order-placement, cancellation, withdrawal or account-balance method. The interface never generates synthetic market prices. Without authenticated, fresh exchange timestamps and executable depth, it will not fill a trade. Only the ledger, orders, account balance and P&L are virtual. Tests use isolated synthetic fixtures, never the running application.

## Start on Windows (Python 3.11+ recommended)

1. Extract this ZIP. Install Python if necessary. Open a terminal inside the extracted `audacity_quant` folder.
2. Copy `.env.example` to `.env` (`copy .env.example .env` in CMD). Set `APP_PASSWORD` to a unique long password (14+ characters). Use `ANGEL_API_KEY` from your own SmartAPI application. Keep this file private. Set actual client local/public IP and MAC header values if required by your broker. Do not share these credentials with anyone or commit them to Git.
3. Run `py -m venv .venv`, then `.venv\Scripts\python -m pip install -r requirements.txt`.
4. Obtain an authorized session: `.venv\Scripts\python login_broker.py` prompts locally for client code, PIN and current TOTP. It saves the resulting JWT locally, not the PIN or TOTP. Alternatively populate `ANGEL_JWT` from your own authorized SmartAPI session. Broker login flows may vary; if the helper fails, use the current official SmartAPI authentication instructions rather than bypassing security requirements.
5. Run `.venv\Scripts\python app.py` (or double-click `start.bat` after configuring `.env`). Open **http://127.0.0.1:8765** in your browser and sign in. The engine starts paused each restart. Enable auto only when ready. Set your paper capital and risk limits in Risk & control. Defaults are conservative and may reject all available lots.
6. On Linux/macOS: `cp .env.example .env`, edit it, run `python3 -m venv .venv`, `.venv/bin/pip install -r requirements.txt`, `.venv/bin/python login_broker.py`, then `.venv/bin/python app.py` (or `./start.sh`). Restrict `.env` and database permissions (`chmod 600 .env ledger.sqlite3`).

Angel One documentation: https://smartapi.angelone.in/docs — market data, historical candles, Greeks and authentication. Broker permissions, rate limits, token expiry, static-IP requirements and current auth flow remain subject to Angel One. Refresh expired JWT locally and restart. Restart always pauses new auto entries; persisted positions and pending exits remain tracked. This package has not been authenticated against a real account.

## Running on a server / phone

The backend is deliberately bound only to 127.0.0.1. Keep it that way. It is not designed to be directly exposed to the public internet. A private Linux VPS can run the same app; use a private VPN or SSH local port forwarding from your device (`ssh -L 8765:127.0.0.1:8765 user@server`) and browse the same local URL. For a reverse proxy deployment you need HTTPS, proper access controls, `APP_HOST` and `SECURE_COOKIE=1`, and an infrastructure/security review. Do not expose port 8765 publicly. The process must stay running during sessions; no hosted instance or uptime guarantee is included. A mobile browser alone cannot run the Python worker.

## What works

- Real Angel One SmartAPI REST FULL quotes (polling, not WebSocket), instrument master and 5-minute completed historical NIFTY candles. Nearest eligible expiry, excluding same-day expiry; strike and lot size come from the broker master. Actual five-level bid/ask books are used for virtual entries and exits. No fill on stale quotes, insufficient depth or excessive spreads. No false fill at last-traded price. Estimates do not model queue position or market impact beyond displayed depth.
- An automatic experimental EMA/RSI/ATR breakout strategy, manual option entry, pause/resume, emergency halt and close-position control. Stop/target, entry window, end-of-day exit, max trade count, capital and daily risk checks. A pending exit stays pending until a fresh executable bid is available. One long option position / one lot only; no naked options, leverage or real execution. Full premium plus fees must fit risk budgets. Auto mode does not guarantee trades.
- Experimental logistic regression predicts 15-minute NIFTY direction from completed candle features. It trains on past data, tests on the chronological last quarter with a gap, compares majority-class baseline. Uncalibrated probabilities, advisory by default. Optional model filter requires agreement and held-out accuracy exceeding majority baseline. It is not a profitability model.
- Live option Greeks, when available; optional delta/IV eligibility gate. Spread-based contract ranking and ATM proximity. Optional NewsAPI news fetch with recent keyword event-risk veto; an optional setting requires a recent headline feed. NewsAPI may have delayed data or plan restrictions. No news data is invented. News keyword filter is not FinBERT or macro prediction.
- Responsive six-screen dashboard with real candle chart, option chain, indicators, model research, paper holdings, P&L, audit log, real observation archive, CSV trade export, JSONL observation export, equity curve and realized drawdown statistics. Persistent SQLite ledger. Feed failure blocks new entries.
- Security baseline: loopback, password hashing (scrypt), throttled login, one expiring session at a time, HttpOnly SameSite cookies, CSRF and exact-origin checking, host validation, strict CSP, no third-party scripts, no browser broker secrets. No real order API exists. Local `.env` and SQLite are not encrypted by the app; use OS disk encryption and access permissions. Logs are not cryptographically tamper-evident. No MFA or independent penetration test yet. Use private access only.

## Not yet implemented / limitations

Full institutional research pipeline (FII/DII feeds, tick WebSocket, full options chain and volatility surface, FinBERT/Chronos/TimesFM, custom option P&L ML, historical expired-options backtesting, stress tests, model registry, automated retraining, multi-strategy capital allocation) is not implemented. The UI explicitly identifies missing modules. A few days of paper trading can test the software, not establish profitability. Historical expired options with timestamped depth, fees, news, and institutional reports are necessary for realistic training and out-of-sample validation. Current costs are user-entered estimated flat per-side charges, not a live tax calculator. Exchange calendar currently checks weekdays and regular IST hours; stale timestamp checks prevent invented holiday fills, but special sessions are not supported. Unresolved overnight positions remain open; expiry settlement is not modeled, so manually resolve ledger issues before expiry. No external notifications, public deployment, audit, guaranteed latency, or security certification. Data licenses and provider access must be checked. This is research software; no financial return is promised.

## Tests

`python -m pip install pytest`, then `python -m pytest -q tests`.
Tests verify virtual depth fills, stale/insufficient data rejection, full-premium risk caps, emergency halt, exit pending, restart persistence, weekend closure and missing credentials. HTTP smoke test covered login, unauthorized rejection, CSRF, auto enable, kill switch and empty real-data-only state. JS syntax checked with Node. Authenticated live feed, long-running behavior and browser visual testing are unverified.

## Railway deployment variant (experimental; not deployed or independently audited)

Use a **private** GitHub repository for these files. Connect Railway to that repo and deploy the Dockerfile. Configure one replica only, disable sleeping for autonomous paper trading, attach a persistent volume at `/data`, and generate a Railway HTTPS domain. Set service variables directly in the Railway dashboard (do not commit secrets):

- `AQ_CLOUD=1`
- `SECURE_COOKIE=1`
- `LEDGER_PATH=/data/ledger.sqlite3`
- `APP_PASSWORD` = unique randomly generated password (prefer 24+ characters)
- `APP_HOST` = generated hostname only if `RAILWAY_PUBLIC_DOMAIN` is not automatically populated
- `ANGEL_API_KEY`, `ANGEL_JWT`, and required verified broker IP/header settings; use the broker's authorized session flow. Never paste credentials into chat. JWT expires and must be renewed through an authorized flow.
- `NEWSAPI_KEY` optional.

Railway injects `PORT`. The container refuses to start in cloud mode without secure cookies, host configuration or a persistent volume. It drops root privileges before running the HTTP application. `/healthz` confirms HTTP process health only, not broker data freshness. Verify the HTTPS URL, login, authentication checks, database persistence, data freshness and manual controls before enabling automation. Keep the website private; add a separate access gateway/MFA and review deployment security before adding broker tokens. No real order-placement code is included. This is an experimental paper-trading MVP; see the limitations above. The earlier local-only deployment remains supported when AQ_CLOUD is unset.
