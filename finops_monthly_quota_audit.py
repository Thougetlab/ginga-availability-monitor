#!/usr/bin/env python3
"""
GINGA-AVAILABILITY-01 — Automated Monthly Free-Quota FinOps Audit (R$ 0,00)
===========================================================================
Zero external dependencies (Python 3 stdlib only). Strictly read-only.
Audits measurable free-tier quotas automatically every month:
  1. Globalping API (GET /v1/limits — zero quota cost)
  2. GitHub Actions Artifacts & Repository Visibility (via GITHUB_TOKEN read-only)
Outputs a sanitized JSON report + Markdown checklist covering Cloudflare Free,
UptimeRobot Free, and Supabase Staging for periodic zero-cost governance.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.request
from typing import Any

GLOBALPING_LIMITS_API = "https://api.globalping.io/v1/limits"
GITHUB_FREE_STORAGE_BYTES = 500 * 1024 * 1024  # 500 MB free included storage
USER_AGENT = "Ginga-FinOps-Monthly-Audit/1.0 (read-only)"


def classify_pct(used_pct: float | None) -> str:
    if used_pct is None:
        return "UNKNOWN"
    if used_pct >= 95.0:
        return "CRITICAL_95"
    if used_pct >= 85.0:
        return "ALERT_85"
    if used_pct >= 70.0:
        return "WARN_70"
    return "OK"


def http_get_json(url: str, token: str = "") -> Any:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def audit_globalping() -> dict[str, Any]:
    try:
        raw = http_get_json(GLOBALPING_LIMITS_API)
        c = raw.get("rateLimit", {}).get("measurements", {}).get("create", {})
        limit = int(c.get("limit") or 250)
        rem = int(c.get("remaining") or 0)
        used = max(0, limit - rem)
        pct = round((used / limit) * 100.0, 2) if limit > 0 else None
        return {
            "service": "Globalping API (sem auth)",
            "plan": "Free ($0)",
            "used": used,
            "limit": limit,
            "used_pct": pct,
            "level": classify_pct(pct),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "service": "Globalping API (sem auth)",
            "plan": "Free ($0)",
            "used": None,
            "limit": 250,
            "used_pct": None,
            "level": "UNKNOWN",
            "error": type(exc).__name__,
        }


def audit_github_repo(repo_full: str, token: str) -> dict[str, Any]:
    try:
        repo = http_get_json(f"https://api.github.com/repos/{repo_full}", token=token)
        is_private = bool(repo.get("private", False))

        # Paginate artifacts (up to 500 recent) to measure storage consumption accurately
        total_bytes = 0
        total_artifacts = 0
        for page in range(1, 6):
            data = http_get_json(
                f"https://api.github.com/repos/{repo_full}/actions/artifacts?per_page=100&page={page}",
                token=token,
            )
            items = data.get("artifacts", [])
            if not items:
                break
            for item in items:
                if not item.get("expired", False):
                    total_bytes += int(item.get("size_in_bytes") or 0)
                    total_artifacts += 1
            if len(items) < 100:
                break

        used_mb = round(total_bytes / (1024 * 1024), 2)
        storage_pct = round((total_bytes / GITHUB_FREE_STORAGE_BYTES) * 100.0, 2)

        # Count recent workflow runs (last 30d, first page of 100)
        runs_data = http_get_json(
            f"https://api.github.com/repos/{repo_full}/actions/runs?per_page=100",
            token=token,
        )
        runs_total = int(runs_data.get("total_count") or 0)

        return {
            "service": f"GitHub Actions ({repo_full})",
            "plan": "Free Public ($0 · min ilimitados)" if not is_private else "Free Private (2.000 min/mês)",
            "is_private": is_private,
            "total_workflow_runs": runs_total,
            "active_artifacts": total_artifacts,
            "storage_used_mb": used_mb,
            "storage_limit_mb": 500.0,
            "used_pct": storage_pct,
            "level": classify_pct(storage_pct),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "service": f"GitHub Actions ({repo_full})",
            "plan": "Free ($0)",
            "used_pct": None,
            "level": "UNKNOWN",
            "error": type(exc).__name__,
        }


def render_markdown(report: dict[str, Any]) -> str:
    month = report["audit_month"]
    gp = report["globalping"]
    gh = report["github_monitor"]
    badge = {
        "OK": "🟢 OK",
        "WARN_70": "🟡 ATENÇÃO (≥70%)",
        "ALERT_85": "🟠 ALERTA (≥85%)",
        "CRITICAL_95": "🔴 CRÍTICO (≥95%)",
        "UNKNOWN": "⚪ VERIFICAR",
    }

    lines = [
        f"### Auditoria Mensal FinOps (`R$ 0,00`) — `{month}`",
        "",
        f"- **Executada em (UTC):** `{report['checked_at_utc']}`",
        "- **Teto permanente autorizado:** **`R$ 0,00`** em custos adicionais de infraestrutura e monitoramento.",
        "",
        "#### Métricas Automatizadas (Alertas `70% / 85% / 95%`)",
        "",
        "| Serviço | Plano | Consumo | Limite Gratuito | % | Status |",
        "| :--- | :--- | :---: | :---: | :---: | :---: |",
        f"| `{gp['service']}` | {gp['plan']} | `{gp.get('used', '—')}` req/h | `{gp.get('limit', 250)}` req/h | "
        f"`{gp.get('used_pct', '—')}%` | {badge.get(gp['level'], gp['level'])} |",
        f"| `{gh['service']}` | {gh['plan']} | `{gh.get('storage_used_mb', '—')} MB` (`{gh.get('active_artifacts', '—')}` artefatos, `{gh.get('total_workflow_runs', '—')}` runs) | `500 MB` | "
        f"`{gh.get('used_pct', '—')}%` | {badge.get(gh['level'], gh['level'])} |",
        "",
        "#### Checklist Mensal de Serviços Sem API Pública Gratuita (Conferência Rápida)",
        "- [ ] **Cloudflare (`gingaai.bio` & `ginga-labs`):** confirmar sem cartão, `0` faturas, DNS `<= 200`, Workers `<= 100k/dia`.",
        "- [ ] **UptimeRobot (`Free 50`):** confirmar `4/50` monitores ativos, `0` créditos SMS, apenas e-mail.",
        "- [ ] **GitHub (`Thouget` / `Thougetlab`):** confirmar sem cartão, todos os Budgets travados em `$0,00`, `Included usage alerts: On`.",
        "- [ ] **Supabase Staging (`rantvvgqvjkpiqgfyqle`):** confirmar cota Free saudável e sem upgrade.",
        "",
        "> **Regra:** se qualquer serviço atingir `>= 70%`, reduzir cadência ou apresentar alternativas gratuitas antes de propor qualquer contratação.",
    ]
    return "\n".join(lines) + "\n"


def run_self_test() -> int:
    assert classify_pct(10.0) == "OK"
    assert classify_pct(70.0) == "WARN_70"
    assert classify_pct(85.0) == "ALERT_85"
    assert classify_pct(95.0) == "CRITICAL_95"
    assert classify_pct(None) == "UNKNOWN"
    print("FINOPS_SELF_TEST_PASS: 5/5 threshold checks verified (OK, 70%, 85%, 95%, UNKNOWN)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Monthly Free-Quota FinOps Audit (R$ 0,00)")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--output", default="")
    parser.add_argument("--summary-md", default="")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    now = dt.datetime.now(dt.timezone.utc)
    repo_full = os.environ.get("GITHUB_REPOSITORY", "Thougetlab/ginga-availability-monitor")
    token = os.environ.get("GITHUB_TOKEN", "")

    gp = audit_globalping()
    gh = audit_github_repo(repo_full, token)
    report = {
        "audit": "ginga_finops_monthly_zero_cost",
        "audit_month": now.strftime("%Y-%m"),
        "checked_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "globalping": gp,
        "github_monitor": gh,
    }
    md = render_markdown(report)

    if args.output:
        os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
    if args.summary_md:
        os.makedirs(os.path.dirname(os.path.abspath(args.summary_md)), exist_ok=True)
        with open(args.summary_md, "w", encoding="utf-8") as fh:
            fh.write(md)

    print(f"FINOPS_AUDIT_DONE month={report['audit_month']} gp={gp['level']} gh={gh['level']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
