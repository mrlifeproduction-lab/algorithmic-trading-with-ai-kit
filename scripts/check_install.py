"""Import test of the project's libraries (prompt 4.2).

Run with the environment active:  python scripts/check_install.py
For each library it prints «OK name version» or «ERROR name reason».
"""
from __future__ import annotations

import importlib
import sys
from importlib import metadata

# name in requirements.txt -> name of the module to import
LIBRARIES: dict[str, str] = {
    "pandas": "pandas",
    "numpy": "numpy",
    "pyyaml": "yaml",
    "python-dotenv": "dotenv",
    "yfinance": "yfinance",
    "matplotlib": "matplotlib",
    "requests": "requests",
    "pytest": "pytest",
}


def main() -> int:
    """Tries to import every library and returns the number of errors."""
    errors = 0
    for name, module in LIBRARIES.items():
        try:
            mod = importlib.import_module(module)
            version = getattr(mod, "__version__", None) or metadata.version(name)
            print(f"OK {name} {version}")
        except Exception as exc:  # any import error must be reported
            errors += 1
            print(f"ERROR {name} {type(exc).__name__}: {exc}")
    print(f"Python {sys.version.split()[0]}")
    return errors


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
