"""Settings. Everything operator specific lives here, so a second operator is a config change."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent

if (ROOT / ".env").exists():
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

SITE = os.environ.get("SITE_BASE", "https://analyst-assessment-production.up.railway.app")
CRM_BASE = os.environ.get("CRM_BASE", SITE + "/api/v1")
CRM_TOKEN = os.environ.get("CRM_TOKEN", "")
CRM_BROWSER = os.environ.get("CRM_BROWSER", f"{SITE}/crm/{CRM_TOKEN}/accounts")
DB_PATH = os.environ.get("DB_PATH", str(ROOT / "state.db"))
DEMO = bool(os.environ.get("DEMO"))  # read-only pages built by tests/build_demo.py
PORT = int(os.environ.get("PORT", "5050"))

PARENT_NAME = "Bellhaven Senior Living (Parent Account)"
# Words that say nothing about WHICH facility it is, ignored when comparing names.
BRAND_WORDS = {"bellhaven", "the", "of", "at", "and"}
# Website wording -> CRM care_type value
CARE_TYPES = {
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
}
# If a scrape returns this much less than the last good one, hold every "no longer on the site" finding.
MAX_DROP = 0.20
