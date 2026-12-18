"""Adopts ONE strategy of the strategies/ folder into the registry (config/strategies.yaml) as a CANDIDATE.

Usage:  python scripts/adopt_strategy.py --id <strategy id> [--tickers SPY,QQQ] [--stop-pct 5] [--change CH-0001]
What it does: reads the folder (it must pass the loader checks), writes ONE sleeve block in config/strategies.yaml:
    type: custom:<id>, the tickers, the parameters of the card, the stop, the fingerprint of the code,
    enabled: false, state: candidate.
A candidate that is off does NOT trade. To let it trade it has to go through the same road as every strategy:
    1. python scripts/run_funnel.py --strategy <id>          (the full validation funnel; reads the lock window once)
    2. python scripts/propose_change.py --type state --component <id> --new-state observation ...
    3. python scripts/apply_state_change.py --id CH-xxxx --confirm "..."
Change control: if the change log already has a reference fingerprint (the setup phase is over), the edit of
config/strategies.yaml must be traced: first write a proposal of type «configuration» for this component
(propose_change.py --type configuration --component <id> ...), then run this script with --change CH-xxxx, then
register it with  apply_state_change.py --register CH-xxxx. Without a reference fingerprint (setup phase) no proposal is needed.
The fingerprint binds the sleeve to the exact files adopted: if card.yaml or strategy.py change afterwards, the registry
refuses the sleeve when it is switched on. A change of rules is a NEW strategy: copy the folder under a new id (rule 9).
Exit code: 0 adopted; 1 refused (clear message); 3 configuration error.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.learning import change_log as cl  # noqa: E402
from tsystem.strategies import plugins  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402


class AdoptError(ValueError):
    """The adoption is refused; the message says why."""


def _block(plugin: plugins.Plugin, tickers: list[str], stop_pct: float | None) -> list[str]:
    lines = [f"  - id: {plugin.id}", f"    type: {plugins.CUSTOM_PREFIX}{plugin.id}",
             f"    tickers: [{', '.join(tickers)}]"]
    params = plugin.card.get("params") or {}
    if params:
        lines.append("    params:")
        lines += [f"      {k}: {v}" for k, v in params.items()]
    else:
        lines.append("    params: {}")
    if stop_pct is not None:
        lines.append(f"    stop_pct: {stop_pct}")
    lines += [f"    code_fingerprint: {plugin.fingerprint}", "    enabled: false", "    state: candidate"]
    return lines


def _insert(text: str, block: list[str]) -> str:
    lines = text.splitlines(keepends=True)
    start = next((i for i, r in enumerate(lines) if re.match(r"^sleeves:", r)), None)
    if start is None:
        raise AdoptError("The key «sleeves:» was not found in config/strategies.yaml.")
    if re.match(r"^sleeves:\s*\[\s*\]\s*(#.*)?$", lines[start].rstrip("\n")):
        lines[start] = "sleeves:\n"
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() and not lines[i].startswith((" ", "#", "-"))),
               len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    if end > 0 and not lines[end - 1].endswith("\n"):
        lines[end - 1] += "\n"
    lines[end:end] = ["\n"] + [b + "\n" for b in block]
    return "".join(lines)


def _check_change_control(root: Path, strategy_id: str, change: str | None) -> None:
    if cl.baseline(root) is None:
        return
    if not change:
        raise AdoptError("Change control is active (the setup phase is over): the edit of config/strategies.yaml must be "
                         "traced. First write a proposal:  python scripts/propose_change.py --type configuration "
                         f"--component {strategy_id} --description \"adopt {strategy_id} as a candidate\" ...  then run "
                         "this script with --change CH-xxxx.")
    try:
        entry = cl.proposals(root).get(change)
        status = cl.status_of(change, root)
    except cl.ChangeError as exc:
        raise AdoptError(str(exc)) from exc
    if entry is None or status != "proposed":
        raise AdoptError(f"{change} is not an open proposal.")
    if entry["type"] != "configuration" or entry.get("component") != strategy_id:
        raise AdoptError(f"{change} must be a «configuration» proposal for the component «{strategy_id}».")
    if cl.fingerprints(root) != entry["snapshot"]:
        raise AdoptError(f"The configuration changed after {change} was written: write the proposal again.")


def adopt(root: Path, strategy_id: str, tickers: list[str] | None = None, stop_pct: float | None = None,
          change: str | None = None) -> dict:
    """Writes the candidate sleeve. Returns what was written. Raises AdoptError, ConfigError or PluginError."""
    cfg = load_config(root)
    validate_config(cfg)
    plugin = plugins.get_plugin(strategy_id, root)
    if not plugin.loadable:
        raise AdoptError("The strategy did not pass the checks:\n  - " + "\n  - ".join(plugin.problems))
    if strategy_id in {s.get("id") for s in (cfg.get("strategies") or {}).get("sleeves") or []}:
        raise AdoptError(f"«{strategy_id}» is already in the registry. A strategy whose files changed is a NEW strategy: "
                         "copy the folder under a new id.")
    chosen = [t.strip().upper() for t in (tickers or plugin.card.get("tickers") or []) if t.strip()]
    if not chosen:
        raise AdoptError("No tickers: give --tickers or fill them in the card.")
    stop = stop_pct if stop_pct is not None else plugin.card.get("stop_pct")
    _check_change_control(root, strategy_id, change)
    path = root / "config" / "strategies.yaml"
    original = path.read_text(encoding="utf-8")
    path.write_text(_insert(original, _block(plugin, chosen, stop)), encoding="utf-8")
    try:
        load_strategies(load_config(root))
    except Exception:
        path.write_text(original, encoding="utf-8")
        raise
    return {"id": strategy_id, "tickers": chosen, "stop_pct": stop, "fingerprint": plugin.fingerprint}


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description="Adopts a strategy of the strategies/ folder as a candidate.")
    parser.add_argument("--id", required=True, help="the id of the strategy (the name of its folder)")
    parser.add_argument("--tickers", default=None, help="comma separated; default: the tickers of the card")
    parser.add_argument("--stop-pct", type=float, default=None, help="default: the stop of the card")
    parser.add_argument("--change", default=None, help="the CH-xxxx proposal (needed once change control is active)")
    args = parser.parse_args(argv)
    try:
        wanted = [t for t in (args.tickers or "").split(",") if t.strip()] or None
        done = adopt(root, args.id, wanted, args.stop_pct, args.change)
    except (AdoptError, plugins.PluginError, RegistryError) as exc:
        print(f"REFUSED: {exc}")
        return 1
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    print(f"Adopted «{done['id']}» as a CANDIDATE (off): tickers {', '.join(done['tickers'])}, stop {done['stop_pct']}.")
    print(f"Code fingerprint {done['fingerprint'][:12]}…  It does NOT trade. Next: python scripts/run_funnel.py --strategy {done['id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
