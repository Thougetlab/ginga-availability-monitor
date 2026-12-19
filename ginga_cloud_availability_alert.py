#!/usr/bin/env python3
"""
GINGA-AVAILABILITY-01 — Cloud 24x7 Multi-ISP Availability Monitor (Read-Only)
=============================================================================
Zero external dependencies (Python 3 stdlib only). Zero credentials required.
Runs multi-ISP Brazilian probes via the public Globalping API (250 tests/h free limit)
and applies TWO-PASS CONFIRMATION (+60s) to distinguish:

  - GREEN (exit 0):
      0 failures across all probes (including AS47583).
  - KNOWN_BASELINE_AS47583_ONLY (exit 0):
      ONLY the pre-existing AS47583 (Hostinger Operations) -> 185.158.133.1 blackhole
      failed. Logged cleanly in snapshot & Markdown summary without false general alarm.
  - TRANSIENT_RECOVERED (exit 0):
      Pass 1 had 1 or >=2 non-AS47583 BR ASN failure(s), but Pass 2 (+60s) recovered.
  - PARTIAL_SINGLE_ISP_PERSISTENT (exit 3):
      EXACTLY 1 non-AS47583 Brazilian ASN failed in BOTH Pass 1 AND Pass 2 (+60s).
      Indisponibilidade parcial persistente (distinct from general outage).
  - CONFIRMED_GENERAL_OUTAGE (exit 2):
      >= 2 distinct non-AS47583 Brazilian ASNs failed in BOTH Pass 1 AND Pass 2 (+60s).
      Indisponibilidade geral confirmada.

Flags:
  --self-test          Run 6 offline deterministic test scenarios and exit 0 on pass.
  --output <path>      Save sanitized JSON snapshot.
  --summary-md <path>  Save Markdown summary table (for GITHUB_STEP_SUMMARY / Issues).
  --confirm-delay <s>  Seconds between Pass 1 and Pass 2 (default 60).
  --test-alert         Emit a clearly marked [TESTE DE ALERTA] report without probing.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import statistics
import sys
import time
import urllib.request
from typing import Any

GLOBALPING_API = "https://api.globalping.io/v1/measurements"
USER_AGENT = "Ginga-Cloud-Availability-Monitor/2.0 (read-only)"
KNOWN_BLACKHOLE_ASN = 47583
DEFAULT_PROBE_LIMIT = 14
HIGH_LATENCY_THRESHOLD_MS = 1500.0

TARGETS: list[dict[str, Any]] = [
    {
        "key": "gingaai_bio",
        "hostname": "gingaai.bio",
        "path": "/",
        "expected_statuses": [200],
        "ignore_known_asn": KNOWN_BLACKHOLE_ASN,
    },
    {
        "key": "supabase_prod",
        "hostname": "rgvobzjrdmzfyjcdafvu.supabase.co",
        "path": "/rest/v1/",
        "expected_statuses": [401],
        "ignore_known_asn": None,
    },
]

BR_PROBE_LOCATIONS = [
    {"country": "BR", "limit": DEFAULT_PROBE_LIMIT},
]


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_json(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: int = 20,
) -> dict[str, Any]:
    data = None
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_globalping_http_measurement(target: dict[str, Any], max_wait_s: int = 45) -> dict[str, Any]:
    payload = {
        "type": "http",
        "target": target["hostname"],
        "locations": BR_PROBE_LOCATIONS,
        "measurementOptions": {
            "protocol": "HTTPS",
            "request": {"method": "GET", "path": target["path"]},
        },
    }
    created = http_json(GLOBALPING_API, method="POST", payload=payload, timeout=20)
    meas_id = created["id"]
    poll_url = f"{GLOBALPING_API}/{meas_id}"

    deadline = time.monotonic() + max_wait_s
    while time.monotonic() < deadline:
        time.sleep(2.5)
        result = http_json(poll_url, method="GET", timeout=20)
        if result.get("status") != "in-progress":
            return summarize_target_measurement(target, result)

    result = http_json(poll_url, method="GET", timeout=20)
    return summarize_target_measurement(target, result)


def summarize_target_measurement(target: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    expected = set(target["expected_statuses"])
    ignore_asn = target.get("ignore_known_asn")

    probes: list[dict[str, Any]] = []
    ok_count = 0
    known_asn_fail_count = 0
    non_ignored_fail_asns: set[int] = set()
    non_ignored_fail_details: list[dict[str, Any]] = []
    latencies_ms: list[float] = []

    for entry in raw.get("results", []):
        probe_info = entry.get("probe", {})
        res = entry.get("result", {})
        asn = int(probe_info.get("asn") or 0)
        city = str(probe_info.get("city") or "unknown")
        network = str(probe_info.get("network") or "unknown")
        status_code = res.get("statusCode")
        status_str = str(res.get("status") or "unknown")
        timings = res.get("timings") or {}
        total_ms = timings.get("total")
        ok = status_str == "finished" and (status_code in expected)

        if ok:
            ok_count += 1
            if isinstance(total_ms, (int, float)):
                latencies_ms.append(float(total_ms))
        else:
            if ignore_asn is not None and asn == ignore_asn:
                known_asn_fail_count += 1
            else:
                non_ignored_fail_asns.add(asn)
                non_ignored_fail_details.append(
                    {
                        "asn": asn,
                        "network": network,
                        "city": city,
                        "status": status_str,
                        "status_code": status_code,
                    }
                )

        probes.append(
            {
                "asn": asn,
                "network": network,
                "city": city,
                "ok": ok,
                "status": status_str,
                "status_code": status_code,
                "total_ms": total_ms,
                "is_known_blackhole_asn": (ignore_asn is not None and asn == ignore_asn),
            }
        )

    median_ms = round(statistics.median(latencies_ms), 1) if latencies_ms else None
    return {
        "target": target["key"],
        "hostname": target["hostname"],
        "measurement_id": raw.get("id"),
        "total_probes": len(probes),
        "ok_probes": ok_count,
        "known_as47583_failures": known_asn_fail_count,
        "non_ignored_failed_asns": sorted(non_ignored_fail_asns),
        "non_ignored_failure_count": len(non_ignored_fail_details),
        "non_ignored_failures": non_ignored_fail_details,
        "median_latency_ms": median_ms,
        "probes": probes,
    }


def evaluate_pass(target_summaries: list[dict[str, Any]]) -> dict[str, Any]:
    reasons: list[str] = []
    known_notes: list[str] = []
    latency_notes: list[str] = []
    has_general_candidate = False
    has_single_isp_candidate = False
    has_known_only = False

    for t in target_summaries:
        key = t["target"]
        fail_asns = t["non_ignored_failed_asns"]
        fail_cnt = len(fail_asns)
        known_cnt = t["known_as47583_failures"]
        median_ms = t["median_latency_ms"]

        if known_cnt > 0:
            known_notes.append(f"{key}: KNOWN_AS47583_BLACKHOLE ({known_cnt} sonda(s))")
            has_known_only = True

        if fail_cnt >= 2:
            has_general_candidate = True
            reasons.append(f"{key}: {fail_cnt} ASNs BR distintos falharam ({fail_asns})")
        elif fail_cnt == 1:
            has_single_isp_candidate = True
            reasons.append(f"{key}: 1 ASN BR falhou ({fail_asns})")

        if median_ms is not None and median_ms > HIGH_LATENCY_THRESHOLD_MS:
            latency_notes.append(f"{key}: latência mediana elevada ({median_ms} ms)")

    if has_general_candidate:
        level = "GENERAL_CANDIDATE"
    elif has_single_isp_candidate:
        level = "PARTIAL_CANDIDATE"
    elif has_known_only:
        level = "KNOWN_BASELINE_AS47583_ONLY"
    else:
        level = "GREEN"

    return {
        "level": level,
        "reasons": reasons,
        "known_notes": known_notes,
        "latency_notes": latency_notes,
        "targets": target_summaries,
    }


def needs_confirmation_pass(pass1: dict[str, Any]) -> bool:
    return pass1["level"] in ("PARTIAL_CANDIDATE", "GENERAL_CANDIDATE")


def decide_final_verdict(pass1: dict[str, Any], pass2: dict[str, Any] | None) -> tuple[str, int]:
    """
    Returns (verdict, exit_code):
      - GREEN -> 0
      - KNOWN_BASELINE_AS47583_ONLY -> 0
      - TRANSIENT_RECOVERED -> 0 (Pass 1 failed on 1 or >=2 ASNs, Pass 2 recovered)
      - PARTIAL_SINGLE_ISP_PERSISTENT -> 3 (1 non-AS47583 BR ASN failed in Pass 1 AND Pass 2)
      - CONFIRMED_GENERAL_OUTAGE -> 2 (>=2 distinct non-AS47583 BR ASNs failed in Pass 1 AND Pass 2)
    """
    l1 = pass1["level"]
    if l1 in ("GREEN", "KNOWN_BASELINE_AS47583_ONLY"):
        return l1, 0

    if pass2 is None:
        return "TRANSIENT_RECOVERED", 0

    l2 = pass2["level"]
    if l1 == "GENERAL_CANDIDATE" and l2 == "GENERAL_CANDIDATE":
        return "CONFIRMED_GENERAL_OUTAGE", 2
    if l2 in ("PARTIAL_CANDIDATE", "GENERAL_CANDIDATE"):
        # At least 1 non-AS47583 ISP failed persistently across both passes
        return "PARTIAL_SINGLE_ISP_PERSISTENT", 3
    return "TRANSIENT_RECOVERED", 0


def render_summary_markdown(report: dict[str, Any]) -> str:
    verdict = report["verdict"]
    checked = report["checked_at_utc"]
    badge = {
        "GREEN": "🟢 GREEN (Operacional)",
        "KNOWN_BASELINE_AS47583_ONLY": "🟡 BASELINE AS47583 (Apenas blackhole conhecido)",
        "TRANSIENT_RECOVERED": "🟡 TRANSIENT_RECOVERED (Recuperou em +60s)",
        "PARTIAL_SINGLE_ISP_PERSISTENT": "🟠 INDISPONIBILIDADE PARCIAL PERSISTENTE (1 operadora BR)",
        "CONFIRMED_GENERAL_OUTAGE": "🔴 INDISPONIBILIDADE GERAL CONFIRMADA (>=2 operadoras BR)",
        "TEST_ALERT": "🧪 TESTE DE ALERTA (Não é incidente real)",
    }.get(verdict, verdict)

    lines = [
        f"### GINGA-AVAILABILITY-01 — {badge}",
        "",
        f"- **Data/Hora (UTC):** `{checked}`",
        f"- **Veredito:** `{verdict}` (exit `{report['exit_code']}`)",
    ]

    if verdict == "TEST_ALERT":
        lines.extend([
            "",
            "> Este é um disparo controlado de validação do fluxo de alertas. **Nenhum incidente real ocorreu.**",
        ])
        return "\n".join(lines) + "\n"

    for label, pdata in (("Passagem 1", report.get("pass1")), ("Passagem 2 (Confirmação)", report.get("pass2"))):
        if not pdata:
            continue
        lines.extend([
            "",
            f"#### {label} (`{pdata['level']}`)",
            "",
            "| Alvo | Sondas OK | Falhas AS47583 (conhecido) | Outros ASNs com falha | Mediana | Measurement ID |",
            "| :--- | :---: | :---: | :--- | :---: | :--- |",
        ])
        for t in pdata["targets"]:
            other = ", ".join(f"AS{a}" for a in t["non_ignored_failed_asns"]) or "—"
            med = f"{t['median_latency_ms']} ms" if t["median_latency_ms"] is not None else "—"
            mid = t["measurement_id"] or "—"
            lines.append(
                f"| `{t['target']}` (`{t['hostname']}`) | **{t['ok_probes']}/{t['total_probes']}** | "
                f"{t['known_as47583_failures']} | {other} | {med} | `{mid}` |"
            )

        # Detail non-ignored failing probes if any
        details: list[str] = []
        for t in pdata["targets"]:
            for d in t.get("non_ignored_failures", []):
                details.append(
                    f"- `{t['target']}`: `AS{d['asn']}` ({d['network']}, {d['city']}) — "
                    f"status=`{d['status']}` http=`{d['status_code']}`"
                )
        if details:
            lines.extend(["", "**Detalhes das falhas (excluindo baseline AS47583):**", *details])

        if pdata.get("known_notes"):
            lines.extend(["", f"**Nota baseline:** {'; '.join(pdata['known_notes'])}"])
        if pdata.get("latency_notes"):
            lines.extend(["", f"**Latência elevada:** {'; '.join(pdata['latency_notes'])}"])

    return "\n".join(lines) + "\n"


def post_optional_webhook(report: dict[str, Any]) -> str:
    url = os.environ.get("ALERT_WEBHOOK_URL", "").strip()
    if not url:
        return "skipped_not_configured"
    if not url.startswith("https://"):
        return "skipped_non_https"

    verdict = report["verdict"]
    prefix = {
        "PARTIAL_SINGLE_ISP_PERSISTENT": "[GINGA-AVAILABILITY][PARCIAL]",
        "CONFIRMED_GENERAL_OUTAGE": "[GINGA-AVAILABILITY][GERAL]",
        "TEST_ALERT": "[GINGA-AVAILABILITY][TESTE]",
    }.get(verdict, "[GINGA-AVAILABILITY]")

    parts = [f"{prefix} {verdict}", f"UTC: {report['checked_at_utc']}"]
    if report.get("pass1", {}).get("reasons"):
        parts.append(f"Pass 1: {'; '.join(report['pass1']['reasons'])}")
    if report.get("pass2") and report["pass2"].get("reasons"):
        parts.append(f"Pass 2: {'; '.join(report['pass2']['reasons'])}")
    msg = "\n".join(parts)

    body = json.dumps({"content": msg, "text": msg}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return f"sent_http_{resp.status}"
    except Exception as exc:  # noqa: BLE001
        return f"send_error_{type(exc).__name__}"


def run_self_test() -> int:
    def make_summary(key: str, fail_asns: list[int], known_cnt: int = 0, med_ms: float = 120.0) -> dict[str, Any]:
        return {
            "target": key,
            "hostname": f"{key}.example.test",
            "measurement_id": "selftest",
            "total_probes": 14,
            "ok_probes": 14 - len(fail_asns) - known_cnt,
            "known_as47583_failures": known_cnt,
            "non_ignored_failed_asns": fail_asns,
            "non_ignored_failure_count": len(fail_asns),
            "non_ignored_failures": [
                {"asn": a, "network": f"ISP-{a}", "city": "São Paulo", "status": "failed", "status_code": None}
                for a in fail_asns
            ],
            "median_latency_ms": med_ms,
            "probes": [],
        }

    # 1. GREEN
    p1 = evaluate_pass([make_summary("gingaai_bio", []), make_summary("supabase_prod", [])])
    assert not needs_confirmation_pass(p1)
    assert decide_final_verdict(p1, None) == ("GREEN", 0)

    # 2. KNOWN_BASELINE_AS47583_ONLY
    p1 = evaluate_pass([make_summary("gingaai_bio", [], known_cnt=2), make_summary("supabase_prod", [])])
    assert not needs_confirmation_pass(p1)
    assert decide_final_verdict(p1, None) == ("KNOWN_BASELINE_AS47583_ONLY", 0)

    # 3. TRANSIENT_SINGLE_ISP -> Pass 2 recovers
    p1 = evaluate_pass([make_summary("gingaai_bio", [28573]), make_summary("supabase_prod", [])])
    p2 = evaluate_pass([make_summary("gingaai_bio", []), make_summary("supabase_prod", [])])
    assert needs_confirmation_pass(p1) and p1["level"] == "PARTIAL_CANDIDATE"
    assert decide_final_verdict(p1, p2) == ("TRANSIENT_RECOVERED", 0)

    # 4. PARTIAL_SINGLE_ISP_PERSISTENT -> 1 ISP fails BOTH passes (exit 3)
    p1 = evaluate_pass([make_summary("gingaai_bio", [28573]), make_summary("supabase_prod", [])])
    p2 = evaluate_pass([make_summary("gingaai_bio", [28573]), make_summary("supabase_prod", [])])
    assert decide_final_verdict(p1, p2) == ("PARTIAL_SINGLE_ISP_PERSISTENT", 3)

    # 5. TRANSIENT_GENERAL -> >=2 ASNs fail Pass 1, Pass 2 recovers
    p1 = evaluate_pass([make_summary("gingaai_bio", [28573, 27699]), make_summary("supabase_prod", [])])
    p2 = evaluate_pass([make_summary("gingaai_bio", []), make_summary("supabase_prod", [])])
    assert needs_confirmation_pass(p1) and p1["level"] == "GENERAL_CANDIDATE"
    assert decide_final_verdict(p1, p2) == ("TRANSIENT_RECOVERED", 0)

    # 6. CONFIRMED_GENERAL_OUTAGE -> >=2 ASNs fail BOTH passes (exit 2)
    p1 = evaluate_pass([make_summary("gingaai_bio", [28573, 27699]), make_summary("supabase_prod", [])])
    p2 = evaluate_pass([make_summary("gingaai_bio", [28573, 7738]), make_summary("supabase_prod", [])])
    assert decide_final_verdict(p1, p2) == ("CONFIRMED_GENERAL_OUTAGE", 2)

    print(
        "SELF_TEST_PASS: 6/6 scenarios verified "
        "(GREEN, KNOWN_BASELINE_AS47583_ONLY, TRANSIENT_SINGLE_ISP, "
        "PARTIAL_SINGLE_ISP_PERSISTENT, TRANSIENT_GENERAL, CONFIRMED_GENERAL_OUTAGE)"
    )
    return 0


def write_text_file(path: str, content: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def main() -> int:
    parser = argparse.ArgumentParser(description="Ginga Cloud 24x7 Multi-ISP Availability Monitor (Read-Only)")
    parser.add_argument("--self-test", action="store_true", help="Run 6 offline deterministic tests and exit")
    parser.add_argument("--output", type=str, default="", help="Optional path to save sanitized JSON snapshot")
    parser.add_argument("--summary-md", type=str, default="", help="Optional path to save Markdown summary")
    parser.add_argument("--confirm-delay", type=int, default=60, help="Seconds to wait before Pass 2 confirmation")
    parser.add_argument("--test-alert", action="store_true", help="Emit controlled TEST_ALERT payload without probing")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    checked_at = utc_now_iso()
    if args.test_alert:
        report: dict[str, Any] = {
            "monitor": "ginga_cloud_availability_alert",
            "checked_at_utc": checked_at,
            "verdict": "TEST_ALERT",
            "exit_code": 0,
            "known_blackhole_asn": KNOWN_BLACKHOLE_ASN,
            "pass1": {"level": "TEST_ALERT", "reasons": ["Controlled validation alert"], "targets": []},
            "pass2": None,
            "webhook_status": "not_triggered",
        }
        report["webhook_status"] = post_optional_webhook(report)
        if args.output:
            write_text_file(args.output, json.dumps(report, indent=2, ensure_ascii=False))
        if args.summary_md:
            write_text_file(args.summary_md, render_summary_markdown(report))
        print(f"VERDICT=TEST_ALERT EXIT_CODE=0 WEBHOOK={report['webhook_status']}")
        return 0

    pass1_summaries = [run_globalping_http_measurement(t) for t in TARGETS]
    pass1 = evaluate_pass(pass1_summaries)

    pass2 = None
    if needs_confirmation_pass(pass1):
        print(
            f"Pass 1 {pass1['level']} ({'; '.join(pass1['reasons'])}). "
            f"Waiting {args.confirm_delay}s for Pass 2 confirmation..."
        )
        time.sleep(max(1, args.confirm_delay))
        pass2_summaries = [run_globalping_http_measurement(t) for t in TARGETS]
        pass2 = evaluate_pass(pass2_summaries)

    verdict, exit_code = decide_final_verdict(pass1, pass2)
    report = {
        "monitor": "ginga_cloud_availability_alert",
        "checked_at_utc": checked_at,
        "verdict": verdict,
        "exit_code": exit_code,
        "known_blackhole_asn": KNOWN_BLACKHOLE_ASN,
        "pass1": pass1,
        "pass2": pass2,
        "webhook_status": "not_triggered",
    }

    if exit_code in (2, 3):
        report["webhook_status"] = post_optional_webhook(report)

    if args.output:
        write_text_file(args.output, json.dumps(report, indent=2, ensure_ascii=False))
    if args.summary_md:
        write_text_file(args.summary_md, render_summary_markdown(report))

    print(f"VERDICT={verdict} EXIT_CODE={exit_code} CHECKED_AT={checked_at}")
    for t in pass1["targets"]:
        print(
            f"  PASS1 {t['target']}: {t['ok_probes']}/{t['total_probes']} OK "
            f"| known_AS47583_fail={t['known_as47583_failures']} "
            f"| other_fail_asns={t['non_ignored_failed_asns']} "
            f"| median_ms={t['median_latency_ms']} "
            f"| id={t['measurement_id']}"
        )
    if pass2 is not None:
        for t in pass2["targets"]:
            print(
                f"  PASS2 {t['target']}: {t['ok_probes']}/{t['total_probes']} OK "
                f"| known_AS47583_fail={t['known_as47583_failures']} "
                f"| other_fail_asns={t['non_ignored_failed_asns']} "
                f"| median_ms={t['median_latency_ms']} "
                f"| id={t['measurement_id']}"
            )
    if pass1["known_notes"]:
        print(f"  NOTE: {'; '.join(pass1['known_notes'])}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
