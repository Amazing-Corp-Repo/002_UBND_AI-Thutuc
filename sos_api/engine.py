"""Compatibility bootstrap for legacy conversation storage and PII masking."""
import sys
from pathlib import Path
from run_server import register_package

ROOT = Path(__file__).resolve().parents[1]
register_package(ROOT)
sys.path.insert(0, str(ROOT / "server"))

from db import store  # noqa: E402
from policy import mask_pii  # noqa: E402
