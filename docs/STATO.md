# Stato del progetto

| Fase | Stato | File toccati | Test eseguiti | Non verificato |
|---|---|---|---|---|
| S · Struttura | completata | CLAUDE.md, requirements.txt, .gitignore, .env.example, config/*.yaml, docs/ARCHITETTURA.md, docs/change_log.md, docs/experiments.csv, scripts/check_install.py, scripts/check_env.py, scripts/show_fingerprint.py, src/tsystem/config/config.py, tests/test_check_env.py, tests/test_smoke.py | `python -m pytest -q` → 30 passed (Linux, Python 3.13); check_install OK; show_fingerprint OK | ambiente virtuale e script su Windows e Mac; check_env su un .env reale |
| I · Indagine | completata (7.2 opzionale non fatto) | providers.py, cleaning.py, validation.py, store.py, indicators.py, asset_study.py, asset_report.py, regimes.py, monitoring/report.py; scripts download_data, check_data_quality, prepare_data, run_asset_study, build_asset_report, show_regimes; tests providers, cleaning, validation, store, indicators, asset_study, report, regimes, helpers; settings.yaml (data, data_quality, regimes, asset_study) | `python -m pytest -q` → 120 passed (Linux, Python 3.13); download reale di 14 ticker; prepare_data 14 OK; studio, report e regimi eseguiti sui dati scaricati | report HTML aperto in un browser; Windows e Mac; filtro di mercato 7.2 (opzionale, richiede la tua idea) |
| S · Strategia | completata nel codice (8.1 attende le tue schede) | indicators.py (ema, rsi, atr, max, min, roc), signals/rules.py, strategies/core.py, sleeves.py, registry.py, analysis/pairing.py, portfolio/sizing.py, risk/limits.py; scripts check_lookahead, build_pairing, show_weights, show_limits; tests signals, lookahead, pairing, sizing, limits, smoke; settings.yaml (pairing, sizing), risk.yaml (max_ticker_pct, max_risk_per_trade_pct, pause_drawdown_pct), config.py | `python -m pytest -q` → 235 passed (Linux, Python 3.13), incluso test di proprietà ripetibile da 2.000 casi; check_lookahead --esempio 20 controlli, 0 falliti; build_pairing --esempio, show_weights --esempio, show_limits (nessun limite / perdita 4%) eseguiti sui dati scaricati | config/strategies.yaml ancora vuoto: schede del 8.1 da scrivere con te; build_pairing senza --esempio (nessun satellite); Windows e Mac |
| T · Test | da fare | | | |
| E · Esecuzione | da fare | | | |
| M · Monitoraggio | da fare | | | |
| A · Apprendimento | da fare | | | |

## Dopo il kit di base
Scanner, pagina di configurazione locale, interfaccia, avvio con doppio clic (installa / configura / avvia / test), prova reale su Windows e Mac, prima release.
