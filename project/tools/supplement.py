"""Recompute supplementary paper results from the archived ESP32 and server logs.

Run with Python 3.10 or later. Pass --plot for the deadline sensitivity figure.
Times logged by the board are truncated to milliseconds. A different deadline
therefore uses reply_ms < threshold_ms. At the actual deadline use the board's
original decision so that submillisecond boundary cases are scored correctly.
"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from analyze import nearest_rank, parse_command, strip_code_block, onoff


ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "project" / "results"
FIELDS = ("fan", "light", "alarm")


def records(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def collect():
    expected = {k["id"]: k["expected"] for k in records(ROOT / "answer-key-v0.3.jsonl")}
    scenarios = {s["id"]: s for s in records(ROOT / "scenarios-v0.3.jsonl")}
    held = {i for i in scenarios if scenarios[i]["split"] == "held-out"}
    required = {(i, str(j)) for i in held for j in range(1, 11)}
    groups = defaultdict(list)
    for path in sorted(RESULTS.glob("*/heldout-*/esp32.csv")):
        with path.open(encoding="utf-8") as stream:
            board = list(csv.DictReader(stream))
        if path.parent.name == "heldout-s3-20261209-160805":
            assert len(board) == 36 and all(r["outcome"] == "transport_failure" for r in board)
            continue
        logs = records(path.with_name("server.jsonl"))
        server = {(s["scenario_id"], s["attempt"]): s for s in logs}
        assert len(board) == len(logs) == len(required)
        assert {(r["id"], r["attempt"]) for r in board} == set(server) == required
        for row in board:
            i = row["id"]
            log = server[i, row["attempt"]]
            assert json.loads(log["record"]) == scenarios[i]["input"]
            accepted = row["outcome"] == "valid_on_time"
            applied = all(row[k] == expected[i][k] for k in FIELDS)
            assert (row["compliant"] == "1") == (accepted and applied)
            if not accepted:
                assert tuple(row[k] for k in FIELDS) == ("off", "off", "on")
            raw = (log.get("raw_reply") or "").strip()
            command = parse_command(raw)
            assert (command is not None) == (row["schema_valid"] == "1")
            correct = command == onoff(expected[i])
            assert (accepted and correct) == (accepted and applied)
            group = (path.parent.parent.name, "JSON" if log["json_mode"] else "plain")
            groups[group].append(dict(
                scenario=i, run=path.parent.name, category=scenarios[i]["category"],
                outcome=row["outcome"], applied=applied, accepted=accepted,
                provider=log["provider"], fenced=raw.startswith(chr(96) * 3),
                valid=command is not None, correct=correct,
                repaired=parse_command(strip_code_block(raw)) == onoff(expected[i]),
                reply=int(row["reply_ms"]), latency=int(row["latency_ms"]),
                api=round(log["api_seconds"] * 1000), log=log))
    assert len(groups) == 4 and all(len(rows) == 900 for rows in groups.values())
    return groups


def compliant_at(row, deadline):
    if deadline == 1700:
        return row["accepted"] and row["correct"]
    return row["correct"] and 0 <= row["reply"] < deadline


def report(groups):
    for group, rows in sorted(groups.items()):
        print("\n", group, "attempts", len(rows))
        received = [r for r in rows if r["reply"] >= 0]
        print("Outcomes", Counter(r["outcome"] for r in rows))
        print("Correct on time", sum(r["accepted"] and r["correct"] for r in rows))
        print("Wrong accepted", sum(r["accepted"] and not r["correct"] for r in rows))
        print("Correct after removing fences from on-time rejects",
              sum(r["repaired"] and r["outcome"] == "invalid_command" for r in rows))
        print("Matched replies, median API ms, median per-request residual ms",
              len(received), median(r["api"] for r in received),
              median(r["reply"] - r["api"] for r in received))
        fallback = sorted(r["latency"] for r in rows if not r["accepted"])
        print("Fallback count, median and p95 ms", len(fallback), median(fallback),
              nearest_rank(fallback, 95))
        print("Strict correct counts by deadline (ms)",
              {d: sum(compliant_at(r, d) for r in rows) for d in (1000, 1700, 2000, 3000, 30000)})
        formats = defaultdict(set)
        provider_formats = defaultdict(set)
        for r in received:
            formats[r["run"], r["scenario"]].add(r["valid"])
            provider_formats[r["run"], r["scenario"], r["provider"]].add(r["fenced"])
        print("Scenario-session pairs with one validity status, mixed status",
              sum(len(v) == 1 for v in formats.values()), sum(len(v) > 1 for v in formats.values()))
        mixed_within_provider = {(run, scenario) for (run, scenario, provider), flags
                                 in provider_formats.items() if len(flags) > 1}
        print("Pairs with both fenced and unfenced replies from the same named provider",
              len(mixed_within_provider))
        for field in ("category", "provider"):
            print(field, "received / fenced / on-time rejects / accepted / correct accepted")
            for label in sorted({r[field] for r in received}):
                subset = [r for r in received if r[field] == label]
                print(label, len(subset), sum(r["fenced"] for r in subset),
                      sum(r["outcome"] == "invalid_command" for r in subset),
                      sum(r["accepted"] for r in subset),
                      sum(r["accepted"] and r["correct"] for r in subset))
        wrong = [r for r in rows if r["category"] == "fault" and not r["applied"]]
        print("Fault errors, including errors on accepted commands", len(wrong),
              sum(r["accepted"] for r in wrong))
    for field in ("bytes_esp_to_laptop", "bytes_laptop_to_esp",
                  "bytes_laptop_to_api", "bytes_api_to_laptop"):
        values = [r["log"][field] for rows in groups.values() for r in rows
                  if r["log"][field] is not None]
        print(field, "count, median, max", len(values), median(values), max(values))


def plot(groups):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 8, "font.family": "serif", "pdf.fonttype": 42,
                         "axes.spines.top": False, "axes.spines.right": False})
    fig, ax = plt.subplots(figsize=(3.48, 2.17))
    deadlines = list(range(500, 3501, 10))
    for (model, mode), rows in sorted(groups.items()):
        rates = [100 * sum(compliant_at(r, d) for r in rows) / len(rows) for d in deadlines]
        colour = "#006899" if model == "gemma" else "#b84400"
        ax.plot([d / 1000 for d in deadlines], rates, color=colour, linewidth=1.2,
                linestyle="-" if mode == "plain" else "--", label=f"{model.title()}, {mode}")
        ax.scatter([1.7], [rates[deadlines.index(1700)]], color=colour, s=9, zorder=4)
    ax.axvline(1.7, color="0.35", linewidth=0.7, linestyle=":", zorder=0)
    ax.set(xlim=(0.5, 3.5), ylim=(0, 102), xticks=[0.5, 1, 1.7, 2, 2.5, 3, 3.5],
           xlabel="Reply deadline (s)", ylabel="Policy compliance (%)")
    ax.legend(ncol=2, loc="lower right", fontsize=6.5, frameon=False, columnspacing=1.1)
    fig.tight_layout(pad=0.25)
    dest = ROOT / "paper" / "generated" / "fig_deadline.pdf"
    dest.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(dest)
    plt.close(fig)
    print("Wrote", dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plot", action="store_true")
    options = parser.parse_args()
    data = collect()
    report(data)
    if options.plot:
        plot(data)
