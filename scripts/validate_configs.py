#!/usr/bin/env python3
"""Validate every YAML/JSON file in the repo plus a few semantic checks.

Helm templates (Go templating) are skipped here - they are covered by `helm lint`.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", ".terraform", "__pycache__", ".pytest_cache"}
HELM_TEMPLATES = ROOT / "deploy" / "helm" / "opspilot" / "templates"
REQUIRED_METRICS = {
    "opspilot_http_requests_total",
    "opspilot_http_request_duration_seconds",
    "opspilot_rag_retrieval_duration_seconds",
    "opspilot_cache_requests_total",
}


def iter_files(*suffixes: str):
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or path.suffix not in suffixes:
            continue
        if SKIP_DIRS.intersection(path.relative_to(ROOT).parts):
            continue
        if HELM_TEMPLATES in path.parents:
            continue
        yield path


def main() -> int:
    errors: list[str] = []
    checked = 0

    for path in iter_files(".yml", ".yaml"):
        checked += 1
        try:
            docs = [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d is not None]
            if not docs:
                errors.append(f"{path}: empty YAML")
        except yaml.YAMLError as exc:
            errors.append(f"{path}: {exc}")

    for path in iter_files(".json"):
        checked += 1
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{path}: {exc}")

    # --- semantic checks -----------------------------------------------------------------
    rules = yaml.safe_load((ROOT / "deploy/observability/alert_rules.yml").read_text())
    alerts = {r["alert"] for g in rules["groups"] for r in g["rules"]}
    for name in ("HighErrorRate", "HighRAGLatencyP95", "LowCacheHitRatio"):
        if name not in alerts:
            errors.append(f"alert_rules.yml: missing alert {name}")
    for g in rules["groups"]:
        for r in g["rules"]:
            if not {"expr", "for", "labels", "annotations"} <= r.keys():
                errors.append(f"alert {r.get('alert')}: missing expr/for/labels/annotations")

    dashboard_path = ROOT / "deploy/observability/grafana/dashboards/opspilot-dashboard.json"
    dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
    exprs = " ".join(
        t["expr"] for p in dashboard["panels"] for t in p.get("targets", []) if "expr" in t
    )
    for metric in REQUIRED_METRICS:
        if metric not in exprs:
            errors.append(f"dashboard: no panel queries {metric}")
    ids = [p["id"] for p in dashboard["panels"]]
    if len(ids) != len(set(ids)):
        errors.append("dashboard: duplicate panel ids")

    values = yaml.safe_load((ROOT / "deploy/helm/opspilot/values.yaml").read_text())
    if values["autoscaling"]["targetCPUUtilizationPercentage"] != 65:
        errors.append("values.yaml: HPA CPU target must be 65")
    if not values["securityContext"]["readOnlyRootFilesystem"]:
        errors.append("values.yaml: readOnlyRootFilesystem must be true")

    deployment = (HELM_TEMPLATES / "deployment.yaml").read_text()
    if not re.search(r"maxUnavailable:\s*0\b", deployment):
        errors.append("deployment.yaml: rollingUpdate.maxUnavailable must be 0")

    app = yaml.safe_load((ROOT / "deploy/argocd/application.yaml").read_text())
    auto = app["spec"]["syncPolicy"]["automated"]
    if not (auto.get("prune") and auto.get("selfHeal")):
        errors.append("argocd application: automated prune and selfHeal must be enabled")

    if errors:
        print("Config validation FAILED:")
        for err in errors:
            print(f"  - {err}")
        return 1
    print(f"Config validation OK: {checked} YAML/JSON files parsed, semantic checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
