from pathlib import Path
import sys

_CLI_DIR = str(Path(__file__).resolve().parent.parent / "cli")
if _CLI_DIR not in sys.path:
    sys.path.insert(0, _CLI_DIR)
