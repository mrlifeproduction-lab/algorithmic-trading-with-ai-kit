# Decision: live trading is possible, protected (rule 4 rewritten)

Date: 2026-12-18. Decided by the author in the chat of the project (the reader must be able to move to live trading).

## What changes
Rule 4 of CLAUDE.md said: «Allowed mode: paper. The code must refuse any other mode and any non-paper endpoint.»
It now says: paper is the default and the only mode written in the settings; live is an operational state that can be
switched on only through the protected activation below. Everything else in the rules is unchanged.

## The protected activation (code: `src/tsystem/execution/trading_mode.py`)
1. **Starts and restarts in paper.** `state/trading_mode.json` missing, unreadable, altered or outdated means paper.
   Every start of the web interface switches live off.
2. **Disclaimer + typed phrase.** A window shows the disclaimer; the reader ticks a box and types
   `I ACCEPT THE RISK OF LIVE TRADING` exactly. The acceptance is tied to the version and the hash of the disclaimer
   text: if the text changes, an old acceptance no longer counts.
3. **Separate live keys.** `LIVE_BROKER_API_KEY` / `LIVE_BROKER_API_SECRET`, different variables from the paper keys.
   Paper keys are sent only to the paper address, live keys only to the live address, and there is no fallback from
   one to the other. The paper field refuses a key that looks live («AK…»), the live field one that looks paper («PK…»).
4. **Recent full preflight.** `scripts/preflight.py` records its outcome in `state/preflight_last.json`; live needs a
   pass, with all tests run and in paper mode, in the last 24 hours.
5. **Tighter limits.** In live mode every risk limit is multiplied by `risk.live_limit_factor` (0.5 in `config/risk.yaml`,
   validated to be above 0 and not above 1). The risk module can only reduce (rule 3 unchanged); leverage stays forbidden.
6. **Only two addresses in the code**, both in `alpaca_adapter.py`: the paper one and the live one. A test counts them.
7. **Going back to paper** is always one click and needs no conditions.

## What this does NOT do
- It does not make any strategy safe or profitable. The shipped strategies are teaching examples, not validated.
- It was never run against the real Alpaca live account: no real order was sent by the author of this change.
- The disclaimer is not legal advice and has not been read by a lawyer. Have it reviewed before you rely on it.

## Tests
`tests/test_live_mode.py` (activation, every refusal, limits, adapter keys and addresses) and the mode tests in
`tests/test_web.py`.
