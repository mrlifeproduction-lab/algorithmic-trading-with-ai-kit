# Stato del progetto

| Fase | Stato | File toccati | Test eseguiti | Non verificato |
|---|---|---|---|---|
| S · Struttura | completata | CLAUDE.md, requirements.txt, .gitignore, .env.example, config/*.yaml, docs/ARCHITETTURA.md, docs/change_log.md, docs/experiments.csv, scripts/check_install.py, scripts/check_env.py, scripts/show_fingerprint.py, src/tsystem/config/config.py, tests/test_check_env.py, tests/test_smoke.py | `python -m pytest -q` → 30 passed (Linux, Python 3.13); check_install OK; show_fingerprint OK | ambiente virtuale e script su Windows e Mac; check_env su un .env reale |
| I · Indagine | completata (7.2 opzionale non fatto) | providers.py, cleaning.py, validation.py, store.py, indicators.py, asset_study.py, asset_report.py, regimes.py, monitoring/report.py; scripts download_data, check_data_quality, prepare_data, run_asset_study, build_asset_report, show_regimes; tests providers, cleaning, validation, store, indicators, asset_study, report, regimes, helpers; settings.yaml (data, data_quality, regimes, asset_study) | `python -m pytest -q` → 120 passed (Linux, Python 3.13); download reale di 14 ticker; prepare_data 14 OK; studio, report e regimi eseguiti sui dati scaricati | report HTML aperto in un browser; Windows e Mac; filtro di mercato 7.2 (opzionale, richiede la tua idea) |
| S · Strategia | da fare | | | |
| T · Test | da fare | | | |
| E · Esecuzione | da fare | | | |
| M · Monitoraggio | da fare | | | |
| A · Apprendimento | da fare | | | |

## Dopo il kit di base
Scanner, pagina di configurazione locale, interfaccia, avvio con doppio clic (installa / configura / avvia / test), prova reale su Windows e Mac, prima release.
