"""Phase 8: what is written for operators has to exist."""

import json
import re
from pathlib import Path

import pytest

from app.domains.platform.health import EXPECTED

ROOT = Path(__file__).resolve().parents[3]
OBS = ROOT / "infrastructure" / "observability"

pytestmark = pytest.mark.skipif(not OBS.exists(), reason="only the backend was copied")


def anchors(path: Path) -> set[str]:
    heads = re.findall(r"^#+ (.+)$", path.read_text(), re.M)
    return {re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-") for h in heads}


def test_every_alert_leads_to_a_section_that_exists():
    links = re.findall(r'runbook: "([^"#]+)#?([^"]*)"', (OBS / "alerts.yml").read_text())
    assert len(links) > 15
    for file, anchor in links:
        path = ROOT / file
        assert path.exists(), file
        assert not anchor or anchor in anchors(path), f"{file}#{anchor}"


def test_every_check_has_an_alert():
    rules = (OBS / "alerts.yml").read_text()
    patterns = re.findall(r'ti_check_late\{name=~?"([^"]+)"\}', rules)
    missing = [c for c in EXPECTED if not any(re.fullmatch(p, c) for p in patterns)]
    assert missing == []


def test_alerts_and_dashboard_use_metrics_that_exist():
    text = (OBS / "alerts.yml").read_text() + (OBS / "grafana/dashboards/tradeintel.json").read_text()
    code = "".join(p.read_text() for p in (ROOT / "backend/app").rglob("*.py"))
    used = {re.sub(r"_(bucket|total|sum|count)$", "", m) for m in re.findall(r"\bti_[a-z_]+", text)}
    assert used and [m for m in used if m not in code] == []
    json.loads((OBS / "grafana/dashboards/tradeintel.json").read_text())


def test_links_between_documents_work():
    broken = []
    for path in [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"), *(ROOT / "security").rglob("*.md")]:
        if path.name == "SPECIFICATION.md":
            continue
        for target in re.findall(r"\]\(([^)\s]+)\)", path.read_text()):
            if "://" in target or target.startswith("mailto:"):
                continue
            file, _, anchor = target.partition("#")
            to = (path.parent / file).resolve() if file else path
            if not to.exists() or (anchor and to.suffix == ".md" and anchor not in anchors(to)):
                broken.append(f"{path.relative_to(ROOT)} -> {target}")
    assert broken == []
