"""Caricamento, validazione e impronta della configurazione (prompt 4.4).

- load_config: legge i tre file YAML e restituisce un dizionario unico.
- validate_config: controlla le regole; solleva ConfigError con messaggi in italiano.
- fingerprint: impronta di riproducibilità (SHA-256, primi 12 caratteri).

Il file .env non viene mai letto da questo modulo.
"""
from __future__ import annotations

import hashlib
import json
import platform
import warnings
from datetime import date
from importlib import metadata
from pathlib import Path
from typing import Any

import yaml

RADICE = Path(__file__).resolve().parents[3]

# Valori predefiniti: usati quando una chiave manca in settings.yaml.
PREDEFINITI: dict[str, dict[str, Any]] = {
    "data": {"warmup_days": 400, "end": None, "download_retries": 2, "download_pause_seconds": 2},
    "data_quality": {"max_gap_calendar_days": 5, "max_daily_move_pct": 25, "max_zero_volume_pct": 1,
                     "min_rows": 504, "max_staleness_days": 5},
    "regimes": {"trend_sma": 200, "vol_lookback": 20, "vol_baseline_lookback": 252,
                "volatile_size_factor": 0.5, "trend_buffer_pct": 0.0},
    "asset_study": {"benchmark": "SPY", "high_lookback": 50, "momentum_horizon": 20, "drop_days": 3,
                    "drop_vol_lookback": 60, "drop_vol_mult": 1.5, "reversion_horizon": 5,
                    "min_events_momentum": 10, "min_events_reversion": 15, "min_ratio": 1.0,
                    "min_days_per_regime": 60, "defensive_max_corr": 0.5, "periods_per_year": 252},
    "pairing": {"max_assets_per_sleeve": 4, "allow_uncertain": False},
    "sizing": {"vol_factor_on_core": False, "min_order_value": 50},
    "backtest": {"whole_shares": True},
    "metrics": {"periods_per_year": 252, "risk_free_pct": 0},
    "lock": {"ledger_path": "state/lock_ledger.json", "require_validated_backtester": True},
    "validation": {"min_trades": 30, "min_return_over_drawdown": 0.5, "max_drawdown_pct": 25,
                   "max_best_trade_share_pct": 30, "min_positive_years_pct": 60},
    "neighbors": {"step_pct": 20, "steps": [-1, 1], "min_pass_pct": 70, "min_median_ratio_pct": 60},
    "walkforward": {"test_months": 6, "min_segments": 4, "min_trades_per_segment": 3, "min_pass_pct": 60},
    "montecarlo": {"n_runs": 1000, "seed": 12345, "max_dd_p95_pct": 30, "min_positive_pct": 70},
    "stress": {"multipliers": [1, 2, 3, 4, 5], "gate_multiplier": 2},
    "selection": {"max_sleeve_corr": 0.6, "min_improvement_pct": 5, "min_trades_lock": 10},
    "reselect": {"interval_months": 3, "min_history_months": 24, "random_draws": 200, "seed": 12345,
                 "min_beat_random_pct": 60},
}

# Valori predefiniti di risk.yaml per le chiavi aggiunte nella fase Strategia.
PREDEFINITI_RISCHIO: dict[str, Any] = {"max_ticker_pct": 80, "max_risk_per_trade_pct": 0.5,
                                       "pause_drawdown_pct": 15}


class ConfigError(ValueError):
    """Errore di configurazione con messaggio chiaro in italiano."""


def _leggi_yaml(percorso: Path) -> dict[str, Any]:
    """Legge un file YAML e verifica che contenga un dizionario."""
    if not percorso.exists():
        raise ConfigError(f"File di configurazione mancante: {percorso}")
    try:
        contenuto = yaml.safe_load(percorso.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"Il file {percorso.name} non è uno YAML valido: {exc}") from exc
    if contenuto is None:
        return {}
    if not isinstance(contenuto, dict):
        raise ConfigError(f"Il file {percorso.name} deve contenere coppie chiave: valore.")
    return contenuto


def load_config(radice: Path | None = None) -> dict[str, Any]:
    """Carica settings.yaml, risk.yaml e strategies.yaml in un unico dizionario."""
    radice = radice or RADICE
    cartella = radice / "config"
    settings = _leggi_yaml(cartella / "settings.yaml")
    for sezione, valori in PREDEFINITI.items():
        blocco = settings.setdefault(sezione, {}) or {}
        settings[sezione] = blocco
        for chiave, valore in valori.items():
            blocco.setdefault(chiave, valore)
    rischio_rel = (settings.get("risk") or {}).get("config_file", "config/risk.yaml")
    return {
        "settings": settings,
        "risk": {**PREDEFINITI_RISCHIO, **_leggi_yaml(radice / rischio_rel)},
        "strategies": _leggi_yaml(cartella / "strategies.yaml"),
    }


def _richiedi(blocco: dict[str, Any], chiave: str, dove: str) -> Any:
    """Restituisce blocco[chiave] o solleva un errore che dice cosa manca e dove."""
    if not isinstance(blocco, dict) or chiave not in blocco:
        raise ConfigError(f"Chiave mancante: «{chiave}» in {dove}.")
    return blocco[chiave]


def _numero(valore: Any, nome: str) -> float:
    """Verifica che il valore sia un numero (non booleano)."""
    if isinstance(valore, bool) or not isinstance(valore, (int, float)):
        raise ConfigError(f"«{nome}» deve essere un numero, trovato: {valore!r}.")
    return float(valore)


def _intero_positivo(valore: Any, nome: str) -> int:
    """Verifica che il valore sia un intero maggiore di zero."""
    if isinstance(valore, bool) or not isinstance(valore, int) or valore <= 0:
        raise ConfigError(f"«{nome}» deve essere un numero intero positivo, trovato: {valore!r}.")
    return valore


def _data(valore: Any, nome: str) -> date:
    """Converte una data nel formato AAAA-MM-GG."""
    if isinstance(valore, date):
        return valore
    try:
        return date.fromisoformat(str(valore))
    except ValueError as exc:
        raise ConfigError(f"«{nome}» deve essere una data nel formato AAAA-MM-GG, trovato: {valore!r}.") from exc


def _lista_ticker(valore: Any, nome: str) -> list[str]:
    """Verifica che sia una lista non vuota di ticker senza duplicati."""
    if not isinstance(valore, list) or not valore:
        raise ConfigError(f"«{nome}» deve essere una lista non vuota di ticker.")
    puliti = [str(t).strip().upper() for t in valore]
    if any(not t for t in puliti):
        raise ConfigError(f"«{nome}» contiene un ticker vuoto.")
    doppi = sorted({t for t in puliti if puliti.count(t) > 1})
    if doppi:
        raise ConfigError(f"«{nome}» contiene ticker duplicati: {', '.join(doppi)}.")
    return puliti


def _valida_broker(s: dict[str, Any]) -> None:
    """Valida la sezione broker (prompt 14.1): indirizzo del conto paper e tempi di rete.

    La regola neutrale rispetto al broker è: l'indirizzo deve essere https e il suo nome di host
    deve dichiararsi «paper». Il confronto esatto con l'indirizzo documentato lo fa l'adattatore.
    """
    br = _richiedi(s, "broker", "settings.yaml")
    url = _richiedi(br, "paper_base_url", "broker")
    if not isinstance(url, str) or not url.strip():
        raise ConfigError("«broker.paper_base_url» è vuoto: indica l'indirizzo del conto paper.")
    pulito = url.strip().rstrip("/")
    if not pulito.startswith("https://"):
        raise ConfigError("«broker.paper_base_url» deve iniziare con https://.")
    host = pulito[len("https://"):].split("/")[0]
    if "paper" not in host.lower():
        raise ConfigError("«broker.paper_base_url» non è un indirizzo del conto paper: il sistema opera "
                          "solo in paper trading.")
    if "@" in pulito:
        raise ConfigError("«broker.paper_base_url» non deve contenere credenziali.")
    for nome in ("timeout_seconds", "retries", "retry_pause_seconds"):
        _intero_positivo(_richiedi(br, nome, "broker"), f"broker.{nome}")


def validate_config(config: dict[str, Any]) -> list[str]:
    """Valida la configurazione. Solleva ConfigError; restituisce l'elenco degli avvisi."""
    avvisi: list[str] = []
    s = config.get("settings") or {}
    r = config.get("risk") or {}

    progetto = _richiedi(s, "project", "settings.yaml")
    modo = _richiedi(progetto, "mode", "project")
    if modo != "paper":
        raise ConfigError(f"Modalità non consentita: «{modo}». L'unica modalità ammessa è «paper».")

    universo = _richiedi(s, "universe", "settings.yaml")
    for nome in ("study_tickers", "engine_candidates", "safe_candidates", "sleeve_tickers"):
        _lista_ticker(_richiedi(universo, nome, "universe"), nome)

    finestre = _richiedi(s, "windows", "settings.yaml")
    inizio = _data(_richiedi(finestre, "selection_start", "windows"), "selection_start")
    fine = _data(_richiedi(finestre, "selection_end", "windows"), "selection_end")
    lock = _data(_richiedi(finestre, "lock_start", "windows"), "lock_start")
    if not inizio < fine < lock:
        raise ConfigError("Le date devono rispettare: selection_start < selection_end < lock_start.")
    if lock > date.today():
        raise ConfigError("«lock_start» è nel futuro: la finestra bloccata deve iniziare prima di oggi.")
    mesi_lock = (date.today().year - lock.year) * 12 + (date.today().month - lock.month)
    if mesi_lock < 12:
        msg = f"AVVISO: la finestra bloccata copre meno di 12 mesi ({max(mesi_lock, 0)}): risultati poco affidabili."
        avvisi.append(msg)
        warnings.warn(msg, stacklevel=2)

    dati = s.get("data") or {}
    for nome in ("warmup_days", "download_retries", "download_pause_seconds"):
        valore = dati.get(nome)
        if isinstance(valore, bool) or not isinstance(valore, int) or valore < 0:
            raise ConfigError(f"«data.{nome}» deve essere un numero intero non negativo, trovato: {valore!r}.")
    if dati.get("end") is not None:
        fine_dati = _data(dati["end"], "data.end")
        if fine_dati <= inizio:
            raise ConfigError("«data.end» deve essere successiva a selection_start.")

    for nome, valore in (s.get("data_quality") or {}).items():
        if _numero(valore, f"data_quality.{nome}") <= 0:
            raise ConfigError(f"«data_quality.{nome}» deve essere un numero positivo.")

    for nome in ("trend_sma", "vol_lookback", "vol_baseline_lookback"):
        _intero_positivo(s["regimes"].get(nome), f"regimes.{nome}")
    fattore = _numero(s["regimes"].get("volatile_size_factor"), "regimes.volatile_size_factor")
    if not 0 < fattore <= 1:
        raise ConfigError("«regimes.volatile_size_factor» deve essere maggiore di 0 e al massimo 1.")
    if _numero(s["regimes"].get("trend_buffer_pct"), "regimes.trend_buffer_pct") < 0:
        raise ConfigError("«regimes.trend_buffer_pct» non può essere negativo.")
    studio = s["asset_study"]
    for nome in ("high_lookback", "momentum_horizon", "drop_days", "drop_vol_lookback", "reversion_horizon",
                 "min_events_momentum", "min_events_reversion", "min_days_per_regime", "periods_per_year"):
        _intero_positivo(studio.get(nome), f"asset_study.{nome}")
    if str(studio.get("benchmark", "")).upper() not in [str(t).upper() for t in universo["study_tickers"]]:
        raise ConfigError("«asset_study.benchmark» deve essere tra gli study_tickers dell'universo.")
    if _numero(studio.get("min_ratio"), "asset_study.min_ratio") < 0:
        raise ConfigError("«asset_study.min_ratio» non può essere negativo.")
    if _numero(studio.get("drop_vol_mult"), "asset_study.drop_vol_mult") <= 0:
        raise ConfigError("«asset_study.drop_vol_mult» deve essere positivo.")
    if not -1 <= _numero(studio.get("defensive_max_corr"), "asset_study.defensive_max_corr") <= 1:
        raise ConfigError("«asset_study.defensive_max_corr» deve essere tra -1 e 1.")

    abb = s["pairing"]
    _intero_positivo(abb.get("max_assets_per_sleeve"), "pairing.max_assets_per_sleeve")
    if not isinstance(abb.get("allow_uncertain"), bool):
        raise ConfigError("«pairing.allow_uncertain» deve essere true oppure false.")
    dim = s["sizing"]
    if not isinstance(dim.get("vol_factor_on_core"), bool):
        raise ConfigError("«sizing.vol_factor_on_core» deve essere true oppure false.")
    if _numero(dim.get("min_order_value"), "sizing.min_order_value") < 0:
        raise ConfigError("«sizing.min_order_value» non può essere negativo.")

    costi = _richiedi(s, "costs", "settings.yaml")
    for nome, valore in costi.items():
        if _numero(valore, nome) < 0:
            raise ConfigError(f"Il costo «{nome}» non può essere negativo.")
    _richiedi(costi, "cost_per_side_pct", "costs")
    if _numero(_richiedi(costi, "cost_stress_multiplier", "costs"), "cost_stress_multiplier") < 1:
        raise ConfigError("«cost_stress_multiplier» deve essere almeno 1.")

    conto = _richiedi(s, "account", "settings.yaml")
    if _numero(_richiedi(conto, "starting_capital", "account"), "starting_capital") <= 0:
        raise ConfigError("«starting_capital» deve essere maggiore di zero.")

    alloc = _richiedi(s, "allocation", "settings.yaml")
    core = _numero(_richiedi(alloc, "core_pct", "allocation"), "core_pct")
    sat = _numero(_richiedi(alloc, "sleeves_pct", "allocation"), "sleeves_pct")
    if not (0 <= core <= 100 and 0 <= sat <= 100):
        raise ConfigError("core_pct e sleeves_pct devono essere tra 0 e 100.")
    if core + sat != 100:
        raise ConfigError(f"core_pct + sleeves_pct deve fare 100, trovato {core + sat:g}.")
    massimo = _richiedi(alloc, "max_sleeves", "allocation")
    if isinstance(massimo, bool) or not isinstance(massimo, int) or massimo < 1:
        raise ConfigError("«max_sleeves» deve essere un numero intero maggiore o uguale a 1.")

    if _richiedi(r, "leverage_allowed", "risk.yaml") is not False:
        raise ConfigError("«leverage_allowed» deve essere false: la leva è vietata.")
    morbida = _numero(_richiedi(r, "soft_daily_loss_pct", "risk.yaml"), "soft_daily_loss_pct")
    pausa = _numero(_richiedi(r, "pause_daily_loss_pct", "risk.yaml"), "pause_daily_loss_pct")
    if morbida >= pausa:
        raise ConfigError("soft_daily_loss_pct deve essere minore di pause_daily_loss_pct.")
    blocco = s["lock"]
    if not isinstance(blocco.get("ledger_path"), str) or not blocco["ledger_path"].strip():
        raise ConfigError("«lock.ledger_path» deve essere un percorso di file.")
    if not isinstance(blocco.get("require_validated_backtester"), bool):
        raise ConfigError("«lock.require_validated_backtester» deve essere true oppure false.")
    v = s["validation"]
    _intero_positivo(v["min_trades"], "validation.min_trades")
    if _numero(v["min_return_over_drawdown"], "validation.min_return_over_drawdown") < 0:
        raise ConfigError("«validation.min_return_over_drawdown» non può essere negativo.")
    for nome in ("max_drawdown_pct", "max_best_trade_share_pct", "min_positive_years_pct"):
        if not 0 <= _numero(v[nome], f"validation.{nome}") <= 100:
            raise ConfigError(f"«validation.{nome}» deve essere una percentuale tra 0 e 100.")
    vic = s["neighbors"]
    if not 0 < _numero(vic["step_pct"], "neighbors.step_pct") < 100:
        raise ConfigError("«neighbors.step_pct» deve essere una percentuale tra 0 e 100 (esclusi).")
    passi = vic["steps"]
    if (not isinstance(passi, list) or not passi
            or any(isinstance(x, bool) or not isinstance(x, int) or x == 0 for x in passi)):
        raise ConfigError("«neighbors.steps» deve essere un elenco di interi diversi da zero, per esempio [-1, 1].")
    for nome in ("min_pass_pct", "min_median_ratio_pct"):
        if not 0 <= _numero(vic[nome], f"neighbors.{nome}") <= 100:
            raise ConfigError(f"«neighbors.{nome}» deve essere una percentuale tra 0 e 100.")
    wf = s["walkforward"]
    for nome in ("test_months", "min_segments", "min_trades_per_segment"):
        _intero_positivo(wf[nome], f"walkforward.{nome}")
    if not 0 <= _numero(wf["min_pass_pct"], "walkforward.min_pass_pct") <= 100:
        raise ConfigError("«walkforward.min_pass_pct» deve essere una percentuale tra 0 e 100.")
    mc = s["montecarlo"]
    _intero_positivo(mc["n_runs"], "montecarlo.n_runs")
    semi = mc["seed"]
    if isinstance(semi, bool) or not isinstance(semi, int) or semi < 0:
        raise ConfigError("«montecarlo.seed» deve essere un intero non negativo.")
    for nome in ("max_dd_p95_pct", "min_positive_pct"):
        if not 0 <= _numero(mc[nome], f"montecarlo.{nome}") <= 100:
            raise ConfigError(f"«montecarlo.{nome}» deve essere una percentuale tra 0 e 100.")
    st = s["stress"]
    molt = st["multipliers"]
    if (not isinstance(molt, list) or len(molt) < 2
            or any(isinstance(x, bool) or not isinstance(x, (int, float)) or x <= 0 for x in molt)
            or list(molt) != sorted(set(molt))):
        raise ConfigError("«stress.multipliers» deve essere un elenco crescente di almeno due numeri positivi "
                          "diversi, per esempio [1, 2, 3, 4, 5].")
    soglia = _numero(st["gate_multiplier"], "stress.gate_multiplier")
    if soglia not in [float(x) for x in molt]:
        raise ConfigError("«stress.gate_multiplier» deve essere uno dei valori di «stress.multipliers».")
    if soglia != _numero(s["costs"]["cost_stress_multiplier"], "costs.cost_stress_multiplier"):
        raise ConfigError("«stress.gate_multiplier» deve coincidere con «costs.cost_stress_multiplier».")
    sel = s["selection"]
    if not -1 <= _numero(sel["max_sleeve_corr"], "selection.max_sleeve_corr") <= 1:
        raise ConfigError("«selection.max_sleeve_corr» deve essere una correlazione tra -1 e 1.")
    if _numero(sel["min_improvement_pct"], "selection.min_improvement_pct") < 0:
        raise ConfigError("«selection.min_improvement_pct» non può essere negativo.")
    _intero_positivo(sel["min_trades_lock"], "selection.min_trades_lock")
    rs = s["reselect"]
    for nome in ("interval_months", "min_history_months", "random_draws"):
        _intero_positivo(rs[nome], f"reselect.{nome}")
    if isinstance(rs["seed"], bool) or not isinstance(rs["seed"], int) or rs["seed"] < 0:
        raise ConfigError("«reselect.seed» deve essere un intero non negativo.")
    if not 0 <= _numero(rs["min_beat_random_pct"], "reselect.min_beat_random_pct") <= 100:
        raise ConfigError("«reselect.min_beat_random_pct» deve essere una percentuale tra 0 e 100.")
    _valida_broker(s)
    ex = _richiedi(s, "execution", "settings.yaml")
    percorso_stato = _richiedi(ex, "state_path", "execution")
    if not isinstance(percorso_stato, str) or not percorso_stato.strip() or Path(percorso_stato).is_absolute():
        raise ConfigError("«execution.state_path» deve essere un percorso relativo alla cartella del progetto.")
    if not 0 <= _numero(_richiedi(ex, "cash_buffer_pct", "execution"), "execution.cash_buffer_pct") < 100:
        raise ConfigError("«execution.cash_buffer_pct» deve essere una percentuale tra 0 e 100 (escluso).")
    if not isinstance(s["backtest"]["whole_shares"], bool):
        raise ConfigError("«backtest.whole_shares» deve essere true oppure false.")
    m = s["metrics"]
    ppy = m["periods_per_year"]
    if isinstance(ppy, bool) or not isinstance(ppy, int) or ppy <= 0:
        raise ConfigError(f"«metrics.periods_per_year» deve essere un intero positivo, trovato: {ppy!r}.")
    if _numero(m["risk_free_pct"], "metrics.risk_free_pct") < 0:
        raise ConfigError("«metrics.risk_free_pct» non può essere negativo.")
    ppy_studio = (s.get("asset_study") or {}).get("periods_per_year")
    if ppy_studio is not None and ppy_studio != ppy:
        raise ConfigError(f"«metrics.periods_per_year» ({ppy}) deve coincidere con «asset_study.periods_per_year» "
                          f"({ppy_studio}).")
    for nome in ("max_ticker_pct", "max_risk_per_trade_pct", "pause_drawdown_pct"):
        valore = _numero(_richiedi(r, nome, "risk.yaml"), nome)
        if not 0 < valore <= 100:
            raise ConfigError(f"«{nome}» deve essere tra 0 (escluso) e 100.")
    if _numero(r["max_total_exposure_pct"], "max_total_exposure_pct") > 100:
        raise ConfigError("«max_total_exposure_pct» non può superare 100: la leva è vietata.")
    for nome in ("max_order_pct", "max_total_exposure_pct"):
        valore = _numero(_richiedi(r, nome, "risk.yaml"), nome)
        if not 0 < valore <= 100:
            raise ConfigError(f"«{nome}» deve essere tra 0 (escluso) e 100.")
    return avvisi


def _versioni_librerie(radice: Path) -> dict[str, str]:
    """Versioni installate delle librerie elencate in requirements.txt."""
    req = radice / "requirements.txt"
    versioni: dict[str, str] = {}
    if not req.exists():
        return versioni
    for riga in req.read_text(encoding="utf-8").splitlines():
        nome = riga.split("#")[0].strip().split("==")[0].split(">=")[0].strip()
        if not nome:
            continue
        try:
            versioni[nome] = metadata.version(nome)
        except metadata.PackageNotFoundError:
            versioni[nome] = "non installata"
    return versioni


def fingerprint(config: dict[str, Any], radice: Path | None = None) -> str:
    """Impronta di riproducibilità: configurazione + dati elaborati + versioni. Mai il .env."""
    radice = radice or RADICE
    h = hashlib.sha256()
    h.update(json.dumps(config, sort_keys=True, default=str).encode("utf-8"))
    cartella_dati = radice / "data" / "processed"
    if cartella_dati.exists():
        for file in sorted(p for p in cartella_dati.rglob("*") if p.is_file() and p.suffix == ".csv"):
            h.update(str(file.relative_to(radice)).encode("utf-8"))
            h.update(hashlib.sha256(file.read_bytes()).digest())
    h.update(platform.python_version().encode("utf-8"))
    h.update(json.dumps(_versioni_librerie(radice), sort_keys=True).encode("utf-8"))
    return h.hexdigest()[:12]
