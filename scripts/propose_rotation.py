"""Proposal of a replacement for a sleeve that leaves (prompt 17.2). READ ONLY.

Run:   python scripts/propose_rotation.py --out <sleeve id>
The sleeve must be in state «review» or «out». The five checks (ticker, correlation, improvement, gates G1-G5,
suspended/burned) are applied to each sleeve on the bench. Writes reports/rotation_<ID>.md, .html and .json.
It changes NO file of the configuration, writes nothing in the state and NEVER reads the lock window.
If nobody satisfies the rules the answer is «no replacement»: the seat stays empty.
Exit code: 0 done; 1 error (clear message); 3 configuration error.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError  # noqa: E402
from tsystem.learning import bench  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402


def main(argv: list[str] | None = None, root: Path = ROOT, data=None, signal_functions=None, log: bool = True) -> int:
    parser = argparse.ArgumentParser(description="Read-only proposal of a replacement from the bench.")
    parser.add_argument("--out", required=True, help="id of the leaving sleeve (state review or out)")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(root)
        validate_config(cfg)
        rep = bench.propose_replacement(cfg, args.out, data=data, signal_functions=signal_functions, root=root, log=log)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    except (bench.BenchError, BacktesterNotValidated, RegistryError, LockLedgerError, FileNotFoundError, ValueError,
            KeyError) as exc:
        print(f"ERROR: {exc}")
        return 1
    paths = bench.save_report(rep, root)
    print(bench.report_markdown(rep))
    print("Written: " + ", ".join(str(p.relative_to(root)) for p in paths))
    print("Nothing was changed; the lock window was NOT read.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
