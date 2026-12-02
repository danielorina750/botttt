# Boom reversal bot — EXECUTING Deriv DEMO orders

**This bot places genuine Deriv demo-account options contracts using `proposal` -> `buy` and tracks them with `proposal_open_contract`. It does NOT send real-money orders.** It is not a paper-trading simulation, but demo funds are virtual. Live orders were not tested in this build environment.

## Strategy

- On a Boom index, detect three consecutive **upward price changes** (pump).
- Wait 30 seconds. During the cooldown, downward ticks do not count.
- After cooldown, require **three consecutive downward changes**, plus EMA(8) < EMA(21).
- Request **PUT / Fall**, 5 ticks duration, USD account, $4 stake initially.
- Wait for the *actual* account settlement. After a profit, stake returns to $4; after a loss or break-even, stake becomes $6 and stays $6 on more losses.
- Only one open contract. Continues until Ctrl+C or an API/network error; no trade-count or take-profit target.
- Resets strategy state after each settled contract, which requires another 21 ticks for EMA warmup.

## Setup on Windows

1. Install Python 3.11 or later.
2. Extract project and open Command Prompt in folder.
3. Run `py -m pip install -r requirements.txt`.
4. In the Deriv developer portal, register a **PAT-type** application and get its **App ID**. Create a **Personal Access Token (PAT)** with the `trade` permission. Use **Options DEMO account**, not a CFD/MT5 account.
5. Copy `.env.example` to `.env` on your own computer (never publish this file) and fill:
   - `DERIV_APP_ID` app ID
   - `DERIV_TOKEN` PAT
   - `DERIV_ACCOUNT_ID` Options **demo** account ID, e.g. code shown by Deriv account API (not an MT5 account)
   - `DERIV_SYMBOL` exact active Boom symbol code discovered below.
6. See accounts with `py boom99_trader.py --accounts` (output may include sensitive account identifiers, do not share publicly). Make sure your chosen ID is **demo**.
7. List Boom symbols with `py boom99_trader.py --list-symbols`.
8. Set `DERIV_SYMBOL` using a returned symbol (do not guess that Boom 99 exists on this API).
9. Run `py boom99_trader.py` (or double-click `run_windows.bat`).
10. Watch `trader.log` and `executed_demo_trades.csv`. Compare contract IDs and settlements with your Deriv **demo** interface.

Example command with explicit symbol: `py boom99_trader.py --symbol YOUR_EXACT_BOOM_SYMBOL`.

## Important protections and limitations

- The code rejects *all* real-money WebSocket URLs; the account OTP must return `/ws/demo`.
- It refuses to start when another contract is already open in the account.
- If connectivity drops or a buy result is uncertain, it **stops** rather than retrying a possible duplicate purchase. Check your demo account's transaction/portfolio history before restarting.
- Request rate limits, contract availability, minimum stake and expiration limits are controlled by Deriv; an unavailable 5-tick PUT contract will cause a logged error.
- Python/transport are compiled and pure strategy unit tests pass. **The Deriv API, authentication, purchase and settlement have not been exercised with real credentials in this environment.**
- No automatic reconnection during trade execution is intentional to avoid duplicate buys and missed contract outcomes.
- The bot does not guarantee profitable trading. $4 + $6 consecutive losses = $10 loss. There is no automatic daily loss stop or take-profit, so monitor closely and stop with Ctrl+C.
- This is an educational demo-account executor; transitioning to a real-money account would require separate risk reviews and testing.

## File guide

- `boom99_trader.py` — executable bot, proposal/buy/settlement, CSV journal
- `deriv_client.py` — PAT / OTP authentication and authenticated WebSocket client
- `strategy.py` — pump/EMA and stake state machine
- `tests/test_strategy.py` — unit tests
- `.env.example` — blank credential configuration template
- `run_windows.bat` — Windows launcher

## References

- https://developers.deriv.com/docs/intro/authentication/
- https://developers.deriv.com/docs/options/websocket/
- https://developers.deriv.com/docs/trading/proposal/
- https://developers.deriv.com/docs/trading/buy/
- https://developers.deriv.com/docs/trading/proposal-open-contract/
