import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = json.loads((ROOT / "vision/contracts/api-fixtures.json").read_bytes())
LEDGER = ROOT / "papers/findings-ledger.json"
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./worldos.db")
if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
REDIS_URL = os.getenv("REDIS_URL")
REVIEW = {"review_status": "draft_awaiting_meaning_review", "claims_allowed": False}
