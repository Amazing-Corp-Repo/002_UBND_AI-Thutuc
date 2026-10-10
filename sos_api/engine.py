"""Compatibility boundary around the existing, regression-tested retrieval engine.

The old engine uses top-level imports. Keep that bootstrap confined here until
its internal modules can be migrated independently of the API contract.
"""
import sys
from pathlib import Path
from run_server import register_package

ROOT = Path(__file__).resolve().parents[1]
register_package(ROOT)
sys.path.insert(0, str(ROOT / "server"))

import orchestrator  # noqa: E402
from db import store  # noqa: E402
from policy import mask_pii  # noqa: E402
from system3.data import api as data_api  # noqa: E402
