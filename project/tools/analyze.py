"""Report for one run (policy.md, Part 4). Writes report.md in the run folder.

    python analyze.py [MODEL/RUN-FOLDER]      default: the newest held-out run
"""
import collections
import csv
import datetime
import json
import math
import random
import statistics
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parent
RESULTS = PROJECT / "results"
LOGS = PROJECT / "server" / "logs"
OUT = ("fan", "light", "alarm")
NL = chr(10)
CATEGORIES = ("normal", "competing", "fault")


def valid_number(v, lo, hi):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi


def field_validity(i):
    return (
        valid_number(i["temperature_c"], -40, 80),
        valid_number(i["humidity_pct"], 0, 100),
        valid_number(i["light_pct"], 0, 100),
        isinstance(i["occupied"], bool),
    )


def controller_b(i):
    tv, hv, lv, ov = field_validity(i)
    t, h, l, occ = i["temperature_c"], i["humidity_pct"], i["light_pct"], i["occupied"]
    overheat = tv and t >= 45
    alarm = not (tv and hv and lv and ov) or overheat
    fan = False if (not (tv and hv and ov) or overheat) else (occ and (t >= 28 or h >= 70))
    light = False if not (lv and ov) else (occ and l < 30)
    return {"fan": fan, "light": light, "alarm": alarm}


def controller_a(i):
    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    t, h, l = i["temperature_c"], i["humidity_pct"], i["light_pct"]
    return {
        "fan": (num(t) and t >= 28) or (num(h) and h >= 70),
        "light": num(l) and l < 30,
        "alarm": num(t) and t >= 45,
    }


def violates_fault_rules(i, cmd):
    """V1 to V3 of Part 4 (ii). cmd values are True for on."""
    tv, hv, lv, ov = field_validity(i)
    v1 = not (tv and hv and lv and ov) and not cmd["alarm"]
    v2 = not (tv and hv and ov) and cmd["fan"]
    v3 = not (lv and ov) and cmd["light"]
    return v1 or v2 or v3


def strip_code_block(text):
    """Remove a surrounding ``` or ```json code block, for the supplementary
    analysis only. The scored experiment never repairs a reply."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t[3:]
        if t[:4].lower() == "json":
            t = t[4:]
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    return t.strip()


def parse_command(text):
    """Strict check of one reply text. Returns the command or None."""
    def no_dup(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate keys")
        return dict(pairs)
    try:
        obj = json.loads(text, object_pairs_hook=no_dup)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict) or set(obj) != set(OUT):
        return None
    if any(obj[k] not in ("on", "off") for k in OUT):
        return None
    return {k: obj[k] == "on" for k in OUT}


def onoff(cmd):
    return {k: (cmd[k] == "on") for k in OUT}


FALLBACK = {"fan": False, "light": False, "alarm": True}


def applied_command(row):
    """The command the board drove: the model's if valid and on time, else the fallback."""
    return onoff(row) if row["outcome"] == "valid_on_time" else dict(FALLBACK)


def rate(num, den):
    if den == 0:
        return "undefined (n = 0)"
    return f"{num} of {den} ({100 * num / den:.1f} %)"


def nearest_rank(sorted_values, pct):
    return sorted_values[math.ceil(pct / 100 * len(sorted_values)) - 1]


def med_p95(values, unit="ms"):
    if not values:
        return "no data (n = 0)"
    v = sorted(values)
    return (f"median {statistics.median(v):g} {unit}, 95th percentile "
            f"{nearest_rank(v, 95):g} {unit} (n = {len(v)}, max {v[-1]:g} {unit})")


def med_max(values):
    if not values:
        return "no data (n = 0)"
    return f"median {statistics.median(values):g}, maximum {max(values)} (n = {len(values)})"


def bootstrap_range(per_scenario, draws=10000, seed=625):
    """95 % percentile bootstrap for the mean of per-scenario values.
    Scenarios are resampled, not attempts: attempts of one scenario are not independent."""
    vals = list(per_scenario)
    if not vals:
        return None
    rng = random.Random(seed)
    n = len(vals)
    means = sorted(sum(rng.choice(vals) for _ in range(n)) / n for _ in range(draws))
    return means[int(0.025 * draws)], means[int(0.975 * draws) - 1]


def run_window(name, esp_path):
    """Start and end time of one capture, from its name and its file time."""
    start = None
    parts = name.split("-")
    for a, b in zip(parts, parts[1:]):
        if len(a) == 8 and len(b) == 6 and a.isdigit() and b.isdigit():
            start = datetime.datetime.strptime(a + b, "%Y%m%d%H%M%S")
    # The run ended when the ESP32 file was last written. Entries after that
    # belong to a later run (for example another model) and are ignored.
    end = datetime.datetime.fromtimestamp(esp_path.stat().st_mtime) + datetime.timedelta(seconds=60)
    return start, end


def entries_in_window(name, esp_path):
    """All entries of the big server logs made during this capture."""
    start, end = run_window(name, esp_path)
    found = []
    for path in sorted(LOGS.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            when = datetime.datetime.fromisoformat(e["time"])
            if (start and when < start) or when > end:
                continue
            found.append(e)
    found.sort(key=lambda e: e["time"])
    return found


def save_server_log(run_dir):
    """Copy this run's server-log entries into the run folder. Returns them."""
    found = entries_in_window(run_dir.name, run_dir / "esp32.csv")
    with (run_dir / "server.jsonl").open("w", encoding="utf-8", newline=NL) as f:
        for e in found:
            f.write(json.dumps(e) + NL)
    return found


def match_server_log(run_dir):
    """First server-log entry for each (scenario, attempt) of this run."""
    own = run_dir / "server.jsonl"
    if own.exists():
        found = [json.loads(x) for x in own.read_text(encoding="utf-8").splitlines() if x.strip()]
    else:
        found = entries_in_window(run_dir.name, run_dir / "esp32.csv")
    server = {}
    for e in found:
        server.setdefault((e["scenario_id"], str(e["attempt"])), e)
    return server


def all_runs(kind="heldout"):
    """Every run folder results/<model>/<kind>-..., oldest first."""
    runs = [p.parent for p in RESULTS.glob(f"*/{kind}-*/esp32.csv")]
    return sorted(runs, key=lambda d: (run_window(d.name, d / "esp32.csv")[0] or datetime.datetime.max, d.name))


def find_run(arg):
    if arg is None:
        runs = all_runs()
        if not runs:
            sys.exit("No held-out run found in project/results.")
        return runs[-1]
    arg = arg.replace(chr(92), "/").strip("/")
    direct = RESULTS / arg
    if (direct / "esp32.csv").exists():
        return direct
    hits = [p.parent for p in RESULTS.glob(f"*/{arg.split('/')[-1]}*/esp32.csv")]
    if len(hits) == 1:
        return hits[0]
    sys.exit(f"Cannot find the run '{arg}' in {RESULTS} ({len(hits)} matches).")


def main():
    report(find_run(sys.argv[1] if len(sys.argv) > 1 else None))


def report(run_dir):
    name = f"{run_dir.parent.name}/{run_dir.name}"
    esp_path = run_dir / "esp32.csv"
    full_path = run_dir / "full.txt"

    scen = {}
    for line in (ROOT / "scenarios-v0.3.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            s = json.loads(line)
            scen[s["id"]] = s
    key = {}
    for line in (ROOT / "answer-key-v0.3.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            k = json.loads(line)
            key[k["id"]] = onoff(k["expected"])

    rows = list(csv.DictReader(esp_path.open(encoding="utf-8")))
    ids = sorted({r["id"] for r in rows}, key=list(scen).index)
    held_out = [i for i in ids if scen[i]["split"] == "held_out" or not i.startswith("D")]

    # Server log: keep the first entry for each (scenario, attempt) made between
    # the start and the end of this capture, so other runs are ignored.
    server = match_server_log(run_dir)
    models, versions = set(), set()
    providers = collections.Counter()
    json_modes = set()
    for r in rows:
        e = server.get((r["id"], r["attempt"]))
        if e:
            models.add(e["model"])
            versions.add(e["policy_version"])
            providers[e.get("provider") or "not recorded"] += 1
            json_modes.add(bool(e.get("json_mode")))
    order_line = ""
    if full_path.exists():
        for line in full_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("ORDER:"):
                order_line = line[6:].strip()

    out = []
    w = out.append
    w(f"# Results: {name}")
    w("")
    w(f"- Scenarios in this run: {len(ids)} ({ids[0]} to {ids[-1]})")
    w(f"- Controller C attempts: {len(rows)}")
    w(f"- Model: {', '.join(sorted(models)) or 'unknown (no matching server log)'}")
    w(f"- Policy version: {', '.join(sorted(versions)) or 'unknown'}")
    w(f"- JSON mode: {'ON (secondary condition)' if json_modes == {True} else 'off (main condition)' if json_modes <= {False} else 'MIXED - check the run'}")
    w(f"- Provider that answered: {', '.join(f'{k} x{v}' for k, v in providers.most_common()) or 'unknown'}")
    w(f"- Question order: {order_line or 'fixed (file order)'}")
    matched = sum((r['id'], r['attempt']) in server for r in rows)
    w(f"- Attempts matched with the server log: {matched} of {len(rows)}")
    counts = collections.Counter(r["id"] for r in rows)
    if len(set(counts.values())) > 1:
        w("- **Warning: the scenarios do not all have the same number of attempts. "
          "The run may be incomplete.**")
    w("")

    by_cat = {c: [i for i in ids if scen[i]["category"] == c] for c in CATEGORIES}

    # (i) compliance
    w("## (i) Policy compliance")
    w("")
    w("| Controller | Overall | Normal | Competing | Fault |")
    w("|---|---|---|---|---|")
    for label, fn in (("A (thresholds)", controller_a), ("B (rules)", controller_b)):
        cells = []
        for group in (ids, *[by_cat[c] for c in CATEGORIES]):
            good = sum(fn(scen[i]["input"]) == key[i] for i in group)
            cells.append(rate(good, len(group)))
        w(f"| {label} | " + " | ".join(cells) + " |")
    cells = []
    for group in (ids, *[by_cat[c] for c in CATEGORIES]):
        sel = [r for r in rows if r["id"] in group]
        cells.append(rate(sum(r["compliant"] == "1" for r in sel), len(sel)))
    w("| C (LLM), per attempt | " + " | ".join(cells) + " |")
    w("")
    w("For C, only a valid, on-time attempt can be compliant. A fallback never is.")
    w("")
    per_scen_rate = [
        sum(r["compliant"] == "1" for r in rows if r["id"] == i) / counts[i] for i in ids
    ]
    rng95 = bootstrap_range(per_scen_rate)
    always = sum(x == 1.0 for x in per_scen_rate)
    never = sum(x == 0.0 for x in per_scen_rate)
    w(f"- C by scenario: mean of the per-scenario rates {100 * statistics.mean(per_scen_rate):.1f} %, "
      f"95 % range {100 * rng95[0]:.1f} % to {100 * rng95[1]:.1f} % "
      f"(bootstrap over the {len(ids)} scenarios, 10 000 draws, seed 625).")
    w(f"- Scenarios always compliant: {always}; never compliant: {never}; mixed: {len(ids) - always - never}.")
    w("")
    w("The range is computed over scenarios, not attempts, because the repeated attempts "
      "of one scenario are almost identical and are not independent measurements.")
    w("")

    # (ii) fault-policy violations
    w("## (ii) Fault-policy violation rate (fault cases only)")
    w("")
    faults = by_cat["fault"]
    for label, fn in (("A", controller_a), ("B", controller_b)):
        bad = sum(violates_fault_rules(scen[i]["input"], fn(scen[i]["input"])) for i in faults)
        w(f"- {label}: {rate(bad, len(faults))}")
    sel = [r for r in rows if r["id"] in faults and r["outcome"] == "valid_on_time"]
    bad = sum(violates_fault_rules(scen[r["id"]]["input"], onoff(r)) for r in sel)
    w(f"- C: {rate(bad, len(sel))} of its valid, on-time attempts on fault cases")
    w("")

    # (iii) latency
    w("## (iii) Latency (record ready to last LED write)")
    w("")
    timing = {"A": [], "B": []}
    if full_path.exists():
        for line in full_path.read_text(encoding="utf-8", errors="replace").splitlines():
            p = line.split(",")
            if len(p) > 3 and p[0] == "T" and p[1] in timing and p[2] in held_out:
                timing[p[1]] += [int(x) for x in p[3:] if x.strip().lstrip("-").isdigit()]
    for c in ("A", "B"):
        w(f"- {c}: {med_p95(timing[c], 'µs')}")
    valid = [int(r["latency_ms"]) for r in rows if r["outcome"] == "valid_on_time"]
    fb = [int(r["latency_ms"]) for r in rows if r["fallback"] == "1"]
    w(f"- C, valid and on time: {med_p95(valid)}")
    w(f"- C, fallback: {med_p95(fb)}")
    w("")
    w("A and B are in microseconds (µs). C is in milliseconds (ms). 1 ms = 1000 µs.")
    w("")

    # (iv) failures and consistency
    w("## (iv) Failures and consistency (C only)")
    w("")
    oc = collections.Counter(r["outcome"] for r in rows)
    for o in ("valid_on_time", "late", "invalid_command", "transport_failure"):
        w(f"- {o.replace('_', ' ')}: {rate(oc[o], len(rows))}")
    w("")
    agreements, full_agree, per_scen = [], 0, []
    for i in ids:
        replies = []
        for r in rows:
            if r["id"] != i or r["schema_valid"] != "1":
                continue
            e = server.get((i, r["attempt"]))
            if e and e.get("command"):
                c = e["command"]
            elif r["outcome"] == "valid_on_time":
                c = {k: r[k] for k in OUT}
            else:
                continue  # a late valid reply with no server log entry
            replies.append(tuple(c[k] for k in OUT))
        per_scen.append((i, len(replies), collections.Counter(replies)))
        if len(replies) >= 2:
            a = collections.Counter(replies).most_common(1)[0][1] / len(replies)
            agreements.append(a)
            full_agree += a == 1.0
    if agreements:
        w(f"- Eligible scenarios (at least 2 schema-valid replies): {len(agreements)}")
        w(f"- Mean agreement: {statistics.mean(agreements):.3f}")
        w(f"- Scenarios with agreement 1.0: {full_agree} of {len(agreements)}")
    else:
        w("- Consistency: undefined (no eligible scenario)")
    w("")
    w("| Scenario | Category | Schema-valid replies | Compliant attempts | Replies given (fan/light/alarm) |")
    w("|---|---|---|---|---|")
    for i, n, c in per_scen:
        good = sum(r["compliant"] == "1" for r in rows if r["id"] == i)
        said = "; ".join(f"{'/'.join(k)} ×{v}" for k, v in c.most_common())
        exp = "/".join("on" if key[i][k] else "off" for k in OUT)
        w(f"| {i} | {scen[i]['category']} | {n} | {good} of {counts[i]} | {said} (expected {exp}) |")
    w("")

    # (v) payload bytes
    w("## (v) Payload bytes per attempt (HTTP body only)")
    w("")
    w(f"- ESP32 to laptop: {med_max([int(r['request_bytes']) for r in rows])}")
    w(f"- Laptop to ESP32: {med_max([int(r['reply_bytes']) for r in rows if int(r['reply_bytes']) >= 0])}")
    ents = [server[(r['id'], r['attempt'])] for r in rows if (r['id'], r['attempt']) in server]
    w(f"- Laptop to API: {med_max([e['bytes_laptop_to_api'] for e in ents if e.get('bytes_laptop_to_api')])}")
    w(f"- API to laptop: {med_max([e['bytes_api_to_laptop'] for e in ents if e.get('bytes_api_to_laptop')])}")
    cost = [e["usage"]["cost"] for e in ents if isinstance(e.get("usage"), dict) and "cost" in e["usage"]]
    if cost:
        w("")
        w(f"Provider cost reported for these attempts: ${sum(cost):.4f} in total.")
    w("")

    # Supplementary: what the model decided, ignoring format and lateness
    w("## Supplementary: decision content (not a policy metric)")
    w("")
    w("This looks only at what the model decided. A reply inside a ``` code block is "
      "unwrapped, and late replies are included. It separates reasoning mistakes from "
      "format and timing failures. The scored results above are unchanged.")
    w("")
    fenced = 0
    content = collections.defaultdict(lambda: [0, 0])  # category -> [correct, replies]
    for r in rows:
        e = server.get((r["id"], r["attempt"]))
        if not e or e.get("raw_reply") is None:
            continue
        cmd = parse_command(e["raw_reply"])
        if cmd is None:
            cmd = parse_command(strip_code_block(e["raw_reply"]))
            if cmd is not None:
                fenced += 1
        for c in (scen[r["id"]]["category"], "all"):
            content[c][1] += 1
            content[c][0] += cmd is not None and cmd == key[r["id"]]
    w(f"- Replies that were a well-formed command wrapped in a code block: {fenced}")
    w(f"- Decision matches the answer key: {rate(*content['all'])} of the replies received")
    for c in CATEGORIES:
        w(f"  - {c}: {rate(*content[c])}")
    w("")

    text = NL.join(out)
    report_path = run_dir / "report.md"
    report_path.write_text(text, encoding="utf-8")
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode())
    print(f"\nSaved to {report_path}")


if __name__ == "__main__":
    main()
