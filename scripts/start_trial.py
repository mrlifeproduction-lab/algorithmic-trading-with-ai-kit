"""Puts a strategy of the strategies/ folder on PAPER trial, or takes it off.

Usage:
  python scripts/start_trial.py --id <strategy id>           start the trial (state observation, switched on)
  python scripts/start_trial.py --id <strategy id> --stop    stop it (back to candidate, switched off)

Needs: the strategy in the registry (button «Add to registry»), the validation funnel passed (gates G1 to G5), the
backtester acceptance test passed and the data prepared. It trades only on the PAPER account (play money).
It does NOT read the locked window: before LIVE the full road is needed, and the switch to live refuses until then.
Exit code: 0 done; 1 refused; 3 configuration error.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config  # noqa: E402
from tsystem.execution.runner import market_zone  # noqa: E402
from tsystem.learning.change_log import ChangeError  # noqa: E402
from tsystem.strategies import trial  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description="Starts or stops the paper trial of a strategy.")
    parser.add_argument("--id", required=True, help="the id of the strategy (the name of its folder)")
    parser.add_argument("--stop", action="store_true", help="take the strategy off trial")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(root)
        today = datetime.now(market_zone(cfg)).date()
        if args.stop:
            done = trial.stop_trial(root, args.id, today)
            print(f"«{done['id']}» is off trial: back to candidate, switched off. The next evening cycle closes what it holds.")
        else:
            done = trial.start_trial(root, args.id, today)
            print(f"«{done['id']}» is ON TRIAL on the PAPER account: state {done['state']}, switched on.")
            print("The evening cycle will trade it with play money. The locked window was NOT read: before LIVE the full road "
                  "is needed, and the switch to live refuses until then.")
    except (trial.TrialError, ChangeError, RegistryError) as exc:
        print(f"REFUSED: {exc}")
        return 1
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
