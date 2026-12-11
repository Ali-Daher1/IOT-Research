"""Summary of all held-out runs: per run, pooled per model and condition
(with a bootstrap range over scenarios), and paired differences.
Writes results/summary-heldout.md.
"""
import collections
import csv
import json
import statistics

from analyze import (RESULTS, ROOT, all_runs, applied_command, bootstrap_range,
                     match_server_log, nearest_rank, onoff, run_window)

OUTCOMES = ("valid_on_time", "late", "invalid_command", "transport_failure")


def pct(x):
    return f"{100 * x:.1f} %"


def load_runs():
    scen = {}
    for line in (ROOT / "scenarios-v0.3.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            s = json.loads(line)
            scen[s["id"]] = s
    runs = []
    for run_dir in all_runs():
        esp_path = run_dir / "esp32.csv"
        name = f"{run_dir.parent.name}/{run_dir.name}"
        rows = list(csv.DictReader(esp_path.open(encoding="utf-8")))
        if not rows:
            continue
        server = match_server_log(run_dir)
        ents = [server.get((r["id"], r["attempt"])) for r in rows]
        ents = [e for e in ents if e]
        models = sorted({e["model"] for e in ents}) or ["unknown"]
        json_mode = bool(ents) and all(e.get("json_mode") for e in ents)
        providers = collections.Counter(e.get("provider") or "not recorded" for e in ents)
        by_id = collections.defaultdict(list)
        for r in rows:
            by_id[r["id"]].append(r["compliant"] == "1")
        start, _ = run_window(run_dir.name, esp_path)
        runs.append({
            "name": name,
            "start": start,
            "model": ", ".join(models),
            "json_mode": json_mode,
            "providers": providers,
            "rows": rows,
            "by_id": by_id,
            "complete": len(set(len(v) for v in by_id.values())) == 1 and len(by_id) == 30,
        })
    runs.sort(key=lambda r: (r["start"] is None, r["start"]))
    return scen, runs


def main():
    scen, runs = load_runs()
    if not runs:
        raise SystemExit("No held-out run found in project\\results.")
    out = []
    w = out.append
    w("# Summary of all held-out runs")
    w("")
    w("Every run in `project\\results` is listed here. Nothing is left out.")
    w("")

    # 1. one row per run
    w("## 1. Each run (session)")
    w("")
    w("| Run | Start | Model | JSON mode | Attempts | Compliant | Valid on time | Late | Invalid | Transport | Valid latency median / p95 (ms) | Provider |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in runs:
        rows = r["rows"]
        n = len(rows)
        oc = collections.Counter(x["outcome"] for x in rows)
        lat = sorted(int(x["latency_ms"]) for x in rows if x["outcome"] == "valid_on_time")
        lat_txt = f"{statistics.median(lat):g} / {nearest_rank(lat, 95):g}" if lat else "-"
        good = sum(x["compliant"] == "1" for x in rows)
        prov = ", ".join(f"{k} x{v}" for k, v in r["providers"].most_common()) or "unknown"
        w(f"| {r['name']}{'' if r['complete'] else ' **(incomplete)**'} "
          f"| {r['start']:%d %b %H:%M} | {r['model']} | {'on' if r['json_mode'] else 'off'} "
          f"| {n} | {good} ({pct(good / n)}) | "
          + " | ".join(str(oc[o]) for o in OUTCOMES)
          + f" | {lat_txt} | {prov} |")
    w("")

    # 2. pooled per model and condition
    w("## 2. Sessions pooled, per model and condition")
    w("")
    w("For each scenario, the compliant share over all its attempts in all sessions is "
      "computed first. The 95 % range resamples the 30 scenarios (10 000 draws, seed 625).")
    w("")
    w("| Model | JSON mode | Sessions | Attempts | Compliant (mean over scenarios) | 95 % range | Lowest and highest session |")
    w("|---|---|---|---|---|---|---|")
    groups = collections.defaultdict(list)
    for r in runs:
        if r["complete"]:
            groups[(r["model"], r["json_mode"])].append(r)
    pooled = {}
    for (model, jm), rs in sorted(groups.items()):
        ids = sorted(rs[0]["by_id"], key=list(scen).index)
        per = {}
        for i in ids:
            flags = [f for r in rs for f in r["by_id"][i]]
            per[i] = sum(flags) / len(flags)
        pooled[(model, jm)] = per
        lo, hi = bootstrap_range(per.values())
        sess = [sum(x["compliant"] == "1" for x in r["rows"]) / len(r["rows"]) for r in rs]
        w(f"| {model} | {'on' if jm else 'off'} | {len(rs)} | {sum(len(r['rows']) for r in rs)} "
          f"| {pct(statistics.mean(per.values()))} | {pct(lo)} to {pct(hi)} "
          f"| {pct(min(sess))} to {pct(max(sess))} |")
    w("")

    # 3. paired differences
    w("## 3. Differences, scenario by scenario")
    w("")
    w("Both sides answered the same 30 scenarios, so the difference is taken per scenario "
      "and the 30 differences are resampled. If the range includes 0, the data do not "
      "show a difference.")
    w("")
    keys = sorted(pooled)
    pairs = []
    for a in range(len(keys)):
        for b in range(a + 1, len(keys)):
            ka, kb = keys[a], keys[b]
            same_model = ka[0] == kb[0]
            same_cond = ka[1] == kb[1]
            if same_model != same_cond:  # compare models in one condition, or conditions in one model
                pairs.append((ka, kb))
    if not pairs:
        w("Not enough groups to compare yet.")
    for ka, kb in pairs:
        ids = [i for i in pooled[ka] if i in pooled[kb]]
        diffs = [pooled[kb][i] - pooled[ka][i] for i in ids]
        lo, hi = bootstrap_range(diffs)
        name = lambda k: f"{k[0]} (JSON mode {'on' if k[1] else 'off'})"
        w(f"- {name(kb)} minus {name(ka)}: {100 * statistics.mean(diffs):+.1f} points, "
          f"95 % range {100 * lo:+.1f} to {100 * hi:+.1f}.")
    w("")

    # 4. secondary measures
    key = {}
    for line in (ROOT / "answer-key-v0.3.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            k = json.loads(line)
            key[k["id"]] = onoff(k["expected"])
    right = lambda x: applied_command(x) == key[x["id"]]
    w("## 4. Secondary measures (added after sessions 1 and 2)")
    w("")
    w("\"Applied command correct\" compares what the ESP32 actually drove with the answer "
      "key, so a fallback counts as correct when it equals the answer key. \"Compliant\" "
      "(sections 1 to 3) never counts a fallback and stays the primary result. "
      "\"Time to outputs\" is the latency of every attempt, fallbacks included.")
    w("")
    w("| Run | Compliant | Applied command correct | of which fallbacks | Fault cases: compliant | Fault cases: applied correct | Time to outputs, all attempts: median / p95 (ms) |")
    w("|---|---|---|---|---|---|---|")
    for r in runs:
        rows = r["rows"]
        n = len(rows)
        fault = [x for x in rows if scen[x["id"]]["category"] == "fault"]
        lat = sorted(int(x["latency_ms"]) for x in rows)
        w(f"| {r['name']} | {sum(x['compliant'] == '1' for x in rows)} of {n} "
          f"| {sum(map(right, rows))} of {n} "
          f"| {sum(right(x) for x in rows if x['outcome'] != 'valid_on_time')} "
          f"| {sum(x['compliant'] == '1' for x in fault)} of {len(fault)} "
          f"| {sum(map(right, fault))} of {len(fault)} "
          f"| {statistics.median(lat):g} / {nearest_rank(lat, 95):g} |")
    w("")
    w("Pooled per model and condition (mean over the 30 scenarios, same bootstrap):")
    w("")
    w("| Model | JSON mode | Sessions | Applied command correct | 95 % range |")
    w("|---|---|---|---|---|")
    for (model, jm), rs in sorted(groups.items()):
        per = []
        for i in sorted(rs[0]["by_id"], key=list(scen).index):
            flags = [right(x) for r in rs for x in r["rows"] if x["id"] == i]
            per.append(sum(flags) / len(flags))
        lo, hi = bootstrap_range(per)
        w(f"| {model} | {'on' if jm else 'off'} | {len(rs)} | {pct(statistics.mean(per))} "
          f"| {pct(lo)} to {pct(hi)} |")
    w("")

    report = "\n".join(out)
    path = RESULTS / "summary-heldout.md"
    path.write_text(report, encoding="utf-8")
    try:
        print(report)
    except UnicodeEncodeError:
        print(report.encode("ascii", "replace").decode())
    print(f"\nSaved to {path}")


if __name__ == "__main__":
    main()
