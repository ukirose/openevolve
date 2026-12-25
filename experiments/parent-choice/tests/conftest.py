import logging
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(KIT), str(KIT.parents[1]), str(KIT / "tests")]
logging.getLogger("openevolve").setLevel(logging.CRITICAL)
