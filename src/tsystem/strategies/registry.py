"""Registro delle strategie: legge e valida config/strategies.yaml (prompt 9.1).

Formato: una voce `core` (una sola) e una lista `sleeves`.
Tipi ammessi: core, dip_buy, breakout, screener.
Stati ammessi: candidata, attiva, in_osservazione, in_revisione, fuori.
Campo facoltativo dei satelliti: bench (panchina, prompt 13.2), ammesso true solo con enabled: false.
"""
from __future__ import annotations

from typing import Any

from tsystem.signals.rules import PARAMETRI_OBBLIGATORI
from tsystem.strategies.core import CoreStrategy
from tsystem.strategies.sleeves import SleeveStrategy

TIPI = {"core", "dip_buy", "breakout", "screener"}
STATI = {"candidata", "attiva", "in_osservazione", "in_revisione", "fuori"}
STATI_ACCESI = {"attiva", "in_osservazione", "in_revisione"}


class RegistryError(ValueError):
    """Errore nel registro delle strategie, con messaggio in italiano."""


def _numerico(valore: Any) -> bool:
    return isinstance(valore, (int, float)) and not isinstance(valore, bool)


def _universo(cfg: dict[str, Any]) -> set[str]:
    u = cfg["settings"]["universe"]
    return {str(t).upper() for chiave in ("study_tickers", "engine_candidates", "safe_candidates",
                                           "sleeve_tickers") for t in u.get(chiave, [])}


def _valida_core(core: dict[str, Any], universo: set[str]) -> None:
    stato = core.get("state", "candidata")
    if stato not in STATI:
        raise RegistryError(f"Core: stato «{stato}» non ammesso. Ammessi: {', '.join(sorted(STATI))}.")
    for chiave in ("engine", "safe"):
        ticker = core.get(chiave)
        if ticker is not None and str(ticker).upper() not in universo:
            raise RegistryError(f"Core: il ticker {chiave} «{ticker}» non è nell'universo.")
    if "trend_sma" in core and not (_numerico(core["trend_sma"]) and core["trend_sma"] >= 1):
        raise RegistryError("Core: «trend_sma» deve essere un numero intero positivo.")
    if "trend_buffer_pct" in core and not (_numerico(core["trend_buffer_pct"]) and core["trend_buffer_pct"] >= 0):
        raise RegistryError("Core: «trend_buffer_pct» deve essere un numero non negativo.")


def _valida_satellite(s: dict[str, Any], universo: set[str]) -> None:
    ident = s.get("id")
    if not ident or " " in str(ident):
        raise RegistryError(f"Satellite senza id valido (serve un nome breve senza spazi): {s!r}.")
    tipo = s.get("type")
    if tipo not in TIPI - {"core"}:
        raise RegistryError(f"{ident}: tipo «{tipo}» non ammesso. Ammessi: breakout, dip_buy, screener.")
    stato = s.get("state")
    if stato not in STATI:
        raise RegistryError(f"{ident}: stato «{stato}» non ammesso. Ammessi: {', '.join(sorted(STATI))}.")
    if not isinstance(s.get("enabled", False), bool):
        raise RegistryError(f"{ident}: «enabled» deve essere true oppure false.")
    if s.get("enabled") and stato not in STATI_ACCESI:
        raise RegistryError(f"{ident}: una strategia accesa deve essere attiva, in_osservazione o in_revisione, "
                            f"non «{stato}».")
    fuori = [t for t in s.get("tickers") or [] if str(t).upper() not in universo]
    if fuori:
        raise RegistryError(f"{ident}: ticker fuori dall'universo: {', '.join(map(str, fuori))}.")
    params = s.get("params") or {}
    for nome in PARAMETRI_OBBLIGATORI.get(tipo, ()):
        if nome not in params:
            raise RegistryError(f"{ident}: manca il parametro obbligatorio «{nome}».")
        if not _numerico(params[nome]):
            raise RegistryError(f"{ident}: il parametro «{nome}» deve essere un numero, trovato {params[nome]!r}.")
    if "bench" in s:
        if not isinstance(s["bench"], bool):
            raise RegistryError(f"{ident}: «bench» (panchina) deve essere true oppure false.")
        if s["bench"] and s.get("enabled"):
            raise RegistryError(f"{ident}: un satellite in panchina (bench: true) deve avere enabled: false.")
    if "stop_pct" in s and s["stop_pct"] is not None and not _numerico(s["stop_pct"]):
        raise RegistryError(f"{ident}: «stop_pct» deve essere un numero.")


def load_strategies(cfg: dict[str, Any]) -> tuple[CoreStrategy | None, list[SleeveStrategy]]:
    """Valida il registro e restituisce (core, satelliti). Solleva RegistryError se qualcosa non va."""
    reg = cfg.get("strategies") or {}
    universo = _universo(cfg)
    core_cfg = reg.get("core")
    core = None
    if core_cfg:
        _valida_core(core_cfg, universo)
        core = CoreStrategy(info={"id": "core", "type": "core", "state": core_cfg.get("state", "candidata"),
                                  "params": dict(core_cfg)}, cfg=cfg)

    satelliti_cfg = reg.get("sleeves") or []
    if not isinstance(satelliti_cfg, list):
        raise RegistryError("«sleeves» deve essere un elenco (anche vuoto: []).")
    visti: set[str] = set()
    satelliti = []
    for s in satelliti_cfg:
        _valida_satellite(s, universo)
        if s["id"] in visti:
            raise RegistryError(f"Id duplicato nel registro: «{s['id']}».")
        visti.add(s["id"])
        info = {"enabled": False, "tickers": [], "params": {}, **s}
        info["tickers"] = [str(t).upper() for t in info["tickers"] or []]
        satelliti.append(SleeveStrategy(info=info))
    accesi = sum(1 for s in satelliti if s.info["enabled"])
    massimo = cfg["settings"]["allocation"]["max_sleeves"]
    if accesi > massimo:
        raise RegistryError(f"Satelliti accesi: {accesi}, ma allocation.max_sleeves è {massimo}.")
    return core, satelliti
