"""Build the paper's tables, figures and numbers from all complete held-out
runs. Writes LaTeX tables, two figures and numbers.tex into paper/generated/.
"""
import collections
import csv
import json
import statistics

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from analyze import (CATEGORIES, FALLBACK, OUT, RESULTS, ROOT, all_runs, applied_command,
                     bootstrap_range,
                     controller_a, controller_b, match_server_log, nearest_rank,
                     onoff, parse_command, strip_code_block, violates_fault_rules)

PAPER = ROOT / "paper" / "generated"
SHORT = {"qwen/qwen3.5-9b": "Qwen", "google/gemma-4-26b-a4b-it": "Gemma"}
OUTCOMES = ("valid_on_time", "late", "invalid_command", "transport_failure")
OUTCOME_LABEL = ("Valid,\non time", "Late", "Invalid\ncommand", "Transport\nfailure")
DEADLINE_MS = 1700


def load():
    scen, key = {}, {}
    for line in (ROOT / "scenarios-v0.3.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            s = json.loads(line)
            scen[s["id"]] = s
    for line in (ROOT / "answer-key-v0.3.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            k = json.loads(line)
            key[k["id"]] = onoff(k["expected"])
    held = [i for i in scen if not i.startswith("D")]
    groups = collections.defaultdict(list)  # (model, json_mode) -> list of runs
    for run_dir in all_runs():
        rows = list(csv.DictReader((run_dir / "esp32.csv").open(encoding="utf-8")))
        counts = collections.Counter(r["id"] for r in rows)
        if len(counts) != 30 or len(set(counts.values())) != 1:
            print(f"SKIPPED (incomplete): {run_dir}")
            continue
        server = match_server_log(run_dir)
        ents = [server[(r["id"], r["attempt"])] for r in rows if (r["id"], r["attempt"]) in server]
        model = SHORT.get(ents[0]["model"], ents[0]["model"]) if ents else run_dir.parent.name
        json_mode = bool(ents) and all(e.get("json_mode") for e in ents)
        timing = {"A": [], "B": []}
        full = run_dir / "full.txt"
        if full.exists():
            for line in full.read_text(encoding="utf-8", errors="replace").splitlines():
                p = line.split(",")
                if len(p) > 3 and p[0] == "T" and p[1] in timing and p[2] in held:
                    timing[p[1]] += [int(x) for x in p[3:] if x.strip().isdigit()]
        groups[(model, json_mode)].append(
            {"dir": run_dir, "rows": rows, "server": server, "timing": timing})
    return scen, key, held, groups


def per_scenario_rate(runs, held, test):
    """For each scenario: share of its attempts (all sessions) passing test."""
    out = []
    for i in held:
        flags = [test(r) for run in runs for r in run["rows"] if r["id"] == i]
        out.append(sum(flags) / len(flags))
    return out


def pct(x, digits=1):
    return f"{100 * x:.{digits}f}"


def write(name, text):
    (PAPER / name).write_text(text, encoding="utf-8", newline="\n")
    print("wrote", name)


def table_compliance(scen, key, held, groups, numbers):
    by_cat = {c: [i for i in held if scen[i]["category"] == c] for c in CATEGORIES}
    lines = [r"\begin{tabular}{@{}lccccc@{}}", r"\toprule",
             r"Controller & Overall & 95\,\% range & Normal & Competing & Fault \\", r"\midrule"]
    for label, fn in (("A (thresholds)", controller_a), ("B (rules)", controller_b)):
        cells = []
        for grp in (held, *[by_cat[c] for c in CATEGORIES]):
            good = sum(fn(scen[i]["input"]) == key[i] for i in grp)
            cells.append(f"{good}/{len(grp)}")
        lines.append(f"{label} & {cells[0]} & -- & {cells[1]} & {cells[2]} & {cells[3]} \\\\")
    lines.append(r"\midrule")
    for (model, jm), runs in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0])):
        rates = per_scenario_rate(runs, held, lambda r: r["compliant"] == "1")
        lo, hi = bootstrap_range(rates)
        cat_cells = []
        for c in CATEGORIES:
            sel = [r for run in runs for r in run["rows"] if r["id"] in by_cat[c]]
            cat_cells.append(pct(sum(r["compliant"] == "1" for r in sel) / len(sel)))
        mode = "JSON mode" if jm else "plain"
        lines.append(f"C, {model}, {mode} & {pct(statistics.mean(rates))} & "
                     f"{pct(lo)}--{pct(hi)} & {cat_cells[0]} & {cat_cells[1]} & {cat_cells[2]} \\\\")
        tag = model + ("Json" if jm else "Plain")
        numbers[tag + "Compliance"] = pct(statistics.mean(rates))
        numbers[tag + "Low"] = pct(lo)
        numbers[tag + "High"] = pct(hi)
        numbers[tag + "Sessions"] = str(len(runs))
        numbers[tag + "Attempts"] = str(sum(len(run["rows"]) for run in runs))
    lines += [r"\bottomrule", r"\end{tabular}"]
    write("tab_compliance.tex", "\n".join(lines) + "\n")


def table_latency(groups, numbers):
    lines = [r"\begin{tabular}{@{}lrrrr@{}}", r"\toprule",
             r"Controller & $n$ & Median & 95th pct. & Max \\", r"\midrule"]
    for c in ("A", "B"):
        v = sorted(x for runs in groups.values() for run in runs for x in run["timing"][c])
        if v:
            lines.append(f"{c} & {len(v)} & {statistics.median(v):g}\\,\\textmu s & "
                         f"{nearest_rank(v, 95):g}\\,\\textmu s & {v[-1]:g}\\,\\textmu s \\\\")
            numbers[c + "MedianUs"] = f"{statistics.median(v):g}"
    lines.append(r"\midrule")
    for (model, jm), runs in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0])):
        rows = [r for run in runs for r in run["rows"]]
        v = sorted(int(r["latency_ms"]) for r in rows if r["outcome"] == "valid_on_time")
        mode = "JSON mode" if jm else "plain"
        lines.append(f"C, {model}, {mode}, valid & {len(v)} & {statistics.median(v):g}\\,ms & "
                     f"{nearest_rank(v, 95):g}\\,ms & {v[-1]:g}\\,ms \\\\")
        rt = sorted(int(r["reply_ms"]) for r in rows if int(r["reply_ms"]) >= 0)
        lines.append(f"\\quad reply time, all replies & {len(rt)} & {statistics.median(rt):g}\\,ms & "
                     f"{nearest_rank(rt, 95):g}\\,ms & {rt[-1]:g}\\,ms \\\\")
        tag = model + ("Json" if jm else "Plain")
        numbers[tag + "MedianMs"] = f"{statistics.median(v):g}"
        numbers[tag + "LatePct"] = pct(sum(r["outcome"] == "late" for r in rows) / len(rows))
    lines += [r"\bottomrule", r"\end{tabular}"]
    write("tab_latency.tex", "\n".join(lines) + "\n")


def table_consistency(scen, key, held, groups):
    lines = [r"\begin{tabular}{@{}lcccc@{}}", r"\toprule",
             r"Model, mode & Sessions & \shortstack{Same answer\\every time} & "
             r"\shortstack{Mean\\agreement} & \shortstack{Compliance,\\lowest--highest\\session} \\",
             r"\midrule"]
    for (model, jm), runs in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0])):
        same, eligible, agreements, sess = 0, 0, [], []
        for run in runs:
            sess.append(sum(r["compliant"] == "1" for r in run["rows"]) / len(run["rows"]))
            for i in held:
                replies = []
                for r in run["rows"]:
                    if r["id"] != i or r["schema_valid"] != "1":
                        continue
                    e = run["server"].get((i, r["attempt"]))
                    c = e["command"] if e and e.get("command") else (
                        {k: r[k] for k in OUT} if r["outcome"] == "valid_on_time" else None)
                    if c:
                        replies.append(tuple(c[k] for k in OUT))
                if len(replies) >= 2:
                    a = collections.Counter(replies).most_common(1)[0][1] / len(replies)
                    eligible += 1
                    agreements.append(a)
                    same += a == 1.0
        mode = "JSON mode" if jm else "plain"
        lines.append(f"{model}, {mode} & {len(runs)} & {same}/{eligible} & "
                     f"{statistics.mean(agreements):.3f} & {pct(min(sess))}--{pct(max(sess))} \\\\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    write("tab_consistency.tex", "\n".join(lines) + "\n")


def table_applied(scen, key, held, groups, numbers):
    """Secondary measures: the command actually driven, and time to outputs over all attempts."""
    right = lambda r: applied_command(r) == key[r["id"]]
    fault = [i for i in held if scen[i]["category"] == "fault"]
    lines = [r"\begin{tabular}{@{}lccccrr@{}}", r"\toprule",
             r" & \multicolumn{2}{c}{All 30 scenarios} & \multicolumn{2}{c}{Fault cases} & "
             r"\multicolumn{2}{c}{Time to outputs} \\",
             r"\cmidrule(lr){2-3}\cmidrule(lr){4-5}\cmidrule(l){6-7}",
             r"Model, mode & Compl. & Applied (95\,\% range) & Compl. & Applied & Median & 95th pct. \\",
             r"\midrule"]
    for (model, jm), runs in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0])):
        comp = per_scenario_rate(runs, held, lambda r: r["compliant"] == "1")
        appl = per_scenario_rate(runs, held, right)
        lo, hi = bootstrap_range(appl)
        fcomp = per_scenario_rate(runs, fault, lambda r: r["compliant"] == "1")
        fappl = per_scenario_rate(runs, fault, right)
        lat = sorted(int(r["latency_ms"]) for run in runs for r in run["rows"])
        mode = "JSON mode" if jm else "plain"
        lines.append(f"{model}, {mode} & {pct(statistics.mean(comp))} & "
                     f"{pct(statistics.mean(appl))} ({pct(lo)}--{pct(hi)}) & "
                     f"{pct(statistics.mean(fcomp))} & {pct(statistics.mean(fappl))} & "
                     f"{statistics.median(lat):g}\\,ms & {nearest_rank(lat, 95):g}\\,ms \\\\")
        tag = model + ("Json" if jm else "Plain")
        numbers[tag + "Applied"] = pct(statistics.mean(appl))
        numbers[tag + "AppliedLow"] = pct(lo)
        numbers[tag + "AppliedHigh"] = pct(hi)
        numbers[tag + "AllMedianMs"] = f"{statistics.median(lat):g}"
        numbers[tag + "AllPctlMs"] = f"{nearest_rank(lat, 95):g}"
    lines += [r"\bottomrule", r"\end{tabular}"]
    write("tab_applied.tex", "\n".join(lines) + "\n")
    numbers["FallbackEqualsKey"] = str(sum(key[i] == FALLBACK for i in held))


def table_delivery(scen, key, held, groups, numbers):
    """Correct commands over all attempts and over accepted replies, and the
    fault-case numbers side by side."""
    fault = {i for i in held if scen[i]["category"] == "fault"}
    right = lambda r: applied_command(r) == key[r["id"]]
    lines = [r"\begin{tabular}{@{}lcccccc@{}}", r"\toprule",
             r" & \multicolumn{3}{c}{All 30 scenarios (900 attempts)} & "
             r"\multicolumn{3}{c}{Fault cases (300 attempts)} \\",
             r"\cmidrule(lr){2-4}\cmidrule(l){5-7}",
             r"Model, mode & \shortstack{Accepted\\replies} & \shortstack{Correct /\\all attempts} & "
             r"\shortstack{Correct /\\accepted} & \shortstack{Accepted\\replies} & "
             r"\shortstack{Violations /\\accepted} & \shortstack{Applied command\\correct} \\",
             r"\midrule"]
    worst = over = 0
    for (model, jm), runs in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0])):
        rows = [r for run in runs for r in run["rows"]]
        acc = [r for r in rows if r["outcome"] == "valid_on_time"]
        ok = [r for r in rows if r["compliant"] == "1"]
        frows = [r for r in rows if r["id"] in fault]
        facc = [r for r in frows if r["outcome"] == "valid_on_time"]
        fbad = sum(violates_fault_rules(scen[r["id"]]["input"], onoff(r)) for r in facc)
        fright = sum(right(r) for r in frows)
        mode = "JSON mode" if jm else "plain"
        lines.append(f"{model}, {mode} & {len(acc)} & {len(ok)} ({pct(len(ok) / len(rows))}\\,\\%) & "
                     f"{len(ok)}/{len(acc)} ({pct(len(ok) / len(acc))}\\,\\%) & {len(facc)} & "
                     f"{fbad}/{len(facc)} & {fright} ({pct(fright / len(frows))}\\,\\%) \\\\")
        tag = model + ("Json" if jm else "Plain")
        numbers[tag + "AcceptedCorrectPct"] = pct(len(ok) / len(acc))
        numbers[tag + "Accepted"] = str(len(acc))
        numbers[tag + "Correct"] = str(len(ok))
        numbers[tag + "TransportCount"] = str(sum(r["outcome"] == "transport_failure" for r in rows))
        numbers[tag + "LateCount"] = str(sum(r["outcome"] == "late" for r in rows))
        numbers[tag + "FaultAccepted"] = str(len(facc))
        numbers[tag + "FaultAppliedPct"] = pct(fright / len(frows))
        worst = max(worst, max(int(r["latency_ms"]) for r in rows))
        over += sum(int(r["latency_ms"]) > 1700 for r in rows)
        got = [decision_of(run["server"].get((r["id"], r["attempt"]))) for run in runs for r in run["rows"]]
        numbers[tag + "DecisionN"] = str(sum(d is not None for d in got))
    lines += [r"\bottomrule", r"\end{tabular}"]
    write("tab_delivery.tex", "\n".join(lines) + "\n")
    numbers["MaxOutputsMs"] = str(worst)
    numbers["OverDeadlineCount"] = str(over)


def decision_of(e):
    if not e or e.get("raw_reply") is None:
        return None
    return parse_command(e["raw_reply"]) or parse_command(strip_code_block(e["raw_reply"]))


def table_errors(scen, key, held, groups):
    """Scenarios where a model's decision (format and lateness ignored) is
    wrong in at least half of its replies, main condition only."""
    def show(v):
        return "null" if v is None else ("yes" if v is True else "no" if v is False else f"{v:g}")
    lines = [r"\begin{tabular}{@{}llccccll@{}}", r"\toprule",
             r"Model & ID & $T$ & $H$ & $L$ & Occ. & Expected & Usual reply (wrong / replies) \\",
             r"\midrule"]
    for (model, jm), runs in sorted(groups.items()):
        if jm:
            continue
        for i in held:
            decs = [decision_of(run["server"].get((i, r["attempt"])))
                    for run in runs for r in run["rows"] if r["id"] == i]
            decs = [d for d in decs if d]
            wrong = [d for d in decs if d != key[i]]
            if decs and len(wrong) / len(decs) >= 0.5:
                usual = collections.Counter(tuple(d[k] for k in OUT) for d in wrong).most_common(1)[0][0]
                f = lambda t: "/".join("on" if x else "off" for x in t)
                inp = scen[i]["input"]
                lines.append(f"{model} & {i} & {show(inp['temperature_c'])} & {show(inp['humidity_pct'])} & "
                             f"{show(inp['light_pct'])} & {show(inp['occupied'])} & "
                             f"{f(tuple(key[i][k] for k in OUT))} & {f(usual)} ({len(wrong)}/{len(decs)}) \\\\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    write("tab_errors.tex", "\n".join(lines) + "\n")


STYLE = {  # colour-blind-safe colours plus hatching, so it also reads in grey
    ("Gemma", False): ("#0072B2", ""),
    ("Gemma", True): ("#56B4E9", "///"),
    ("Qwen", False): ("#D55E00", ""),
    ("Qwen", True): ("#E69F00", "///"),
}


def setup():
    plt.rcParams.update({"font.size": 8, "font.family": "serif", "axes.spines.top": False,
                         "axes.spines.right": False, "pdf.fonttype": 42})


def fig_outcomes(groups):
    setup()
    fig, ax = plt.subplots(figsize=(3.45, 2.2))
    order = sorted(groups, key=lambda k: (k[0], k[1]))
    width = 0.8 / len(order)
    for n, k in enumerate(order):
        runs = groups[k]
        shares, lows, highs = [], [], []
        for o in OUTCOMES:
            per = [sum(r["outcome"] == o for r in run["rows"]) / len(run["rows"]) for run in runs]
            total = sum(len(run["rows"]) for run in runs)
            s = sum(sum(r["outcome"] == o for r in run["rows"]) for run in runs) / total
            shares.append(100 * s)
            lows.append(100 * (s - min(per)))
            highs.append(100 * (max(per) - s))
        x = [j + (n - (len(order) - 1) / 2) * width for j in range(len(OUTCOMES))]
        colour, hatch = STYLE.get(k, ("#777777", ""))
        # one bar at a time: a hatched bar of height 0 draws stray lines in some PDF viewers
        for j, (xi, s) in enumerate(zip(x, shares)):
            if s == 0:
                continue
            ax.bar(xi, s, width * 0.92, color=colour, hatch=hatch, edgecolor="black", linewidth=0.4,
                   yerr=[[lows[j]], [highs[j]]] if len(runs) > 1 else None,
                   error_kw={"elinewidth": 0.6, "capsize": 1.5})
        ax.bar(0, 0, 0, color=colour, hatch=hatch, edgecolor="black", linewidth=0.4,
               label=f"{k[0]}, {'JSON mode' if k[1] else 'plain'}")
        for xi, s in zip(x, shares):
            ax.text(xi, s + 1.5 + (0 if len(runs) == 1 else 3), "<1" if 0 < s < 0.5 else f"{s:.0f}", ha="center", va="bottom", fontsize=6)
    ax.set_xticks(range(len(OUTCOMES)))
    ax.set_xticklabels(OUTCOME_LABEL)
    ax.set_ylabel("Share of attempts (%)")
    ax.set_ylim(0, 112)
    ax.legend(frameon=False, fontsize=6.5, loc="upper right", ncol=1)
    fig.tight_layout(pad=0.3)
    fig.savefig(PAPER / "fig_outcomes.pdf")
    plt.close(fig)
    print("wrote fig_outcomes.pdf")


def fig_jsonmode(held, groups):
    setup()
    fig, ax = plt.subplots(figsize=(3.45, 2.0))
    models = sorted({k[0] for k in groups})
    width = 0.36
    for n, jm in enumerate((False, True)):
        for j, m in enumerate(models):
            runs = groups.get((m, jm))
            if not runs:
                continue
            rates = per_scenario_rate(runs, held, lambda r: r["compliant"] == "1")
            mean = statistics.mean(rates)
            lo, hi = bootstrap_range(rates)
            colour, hatch = STYLE.get((m, jm), ("#777777", ""))
            x = j + (n - 0.5) * width
            ax.bar(x, 100 * mean, width * 0.92, color=colour, hatch=hatch, edgecolor="black", linewidth=0.4,
                   yerr=[[100 * (mean - lo)], [100 * (hi - mean)]],
                   error_kw={"elinewidth": 0.7, "capsize": 2})
            ax.text(x, 100 * hi + 2, f"{100 * mean:.1f}", ha="center", va="bottom", fontsize=6.5)
            ax.text(x, 3, "JSON\nmode" if jm else "plain", ha="center", va="bottom", fontsize=6,
                    bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.6})
    ax.axhline(100, color="black", linewidth=0.5, linestyle=":")
    ax.text(len(models) - 0.5, 101, "Controller B", ha="right", va="bottom", fontsize=6)
    ax.set_xticks(range(len(models)))
    ax.set_xticklabels(models)
    ax.set_ylabel("Policy compliance (%)")
    ax.set_ylim(0, 115)
    fig.tight_layout(pad=0.3)
    fig.savefig(PAPER / "fig_jsonmode.pdf")
    plt.close(fig)
    print("wrote fig_jsonmode.pdf")


def main():
    PAPER.mkdir(parents=True, exist_ok=True)
    scen, key, held, groups = load()
    if not groups:
        raise SystemExit("No complete held-out run found.")
    numbers = {}
    table_compliance(scen, key, held, groups, numbers)
    table_latency(groups, numbers)
    table_consistency(scen, key, held, groups)
    table_errors(scen, key, held, groups)
    table_applied(scen, key, held, groups, numbers)
    table_delivery(scen, key, held, groups, numbers)
    fig_outcomes(groups)
    fig_jsonmode(held, groups)
    # fault-policy violations and format failures, per group
    for (model, jm), runs in groups.items():
        tag = model + ("Json" if jm else "Plain")
        sel = [r for run in runs for r in run["rows"]
               if scen[r["id"]]["category"] == "fault" and r["outcome"] == "valid_on_time"]
        bad = sum(violates_fault_rules(scen[r["id"]]["input"], onoff(r)) for r in sel)
        numbers[tag + "Violations"] = f"{bad} of {len(sel)}"
        rows = [r for run in runs for r in run["rows"]]
        numbers[tag + "InvalidPct"] = pct(sum(r["outcome"] == "invalid_command" for r in rows) / len(rows))
        got = [(r, decision_of(run["server"].get((r["id"], r["attempt"])))) for run in runs for r in run["rows"]]
        got = [(r, d) for r, d in got if d]
        numbers[tag + "DecisionPct"] = pct(sum(d == key[r["id"]] for r, d in got) / len(got))
    # paired differences (per scenario), as in summarize.py section 3
    rates = {k: per_scenario_rate(v, held, lambda r: r["compliant"] == "1") for k, v in groups.items()}

    def difference(name, a, b):
        if a in rates and b in rates:
            d = [x - y for x, y in zip(rates[a], rates[b])]
            lo, hi = bootstrap_range(d)
            numbers[name] = f"{100 * statistics.mean(d):+.1f}"
            numbers[name + "Low"] = f"{100 * lo:+.1f}"
            numbers[name + "High"] = f"{100 * hi:+.1f}"
    difference("GemmaJsonGain", ("Gemma", True), ("Gemma", False))
    difference("QwenJsonGain", ("Qwen", True), ("Qwen", False))
    difference("ModelGapPlain", ("Qwen", False), ("Gemma", False))
    difference("ModelGapJson", ("Qwen", True), ("Gemma", True))
    # counts used in the text
    total = fenced = invalid = 0
    for (model, jm), runs in groups.items():
        for run in runs:
            total += len(run["rows"])
            if model == "Gemma" and not jm:
                for r in run["rows"]:
                    if r["outcome"] == "invalid_command":
                        invalid += 1
                        e = run["server"].get((r["id"], r["attempt"]))
                        fenced += ((e or {}).get("raw_reply") or "").strip().startswith("```")
    numbers["TotalAttempts"] = str(total)
    numbers["TotalRuns"] = str(sum(len(v) for v in groups.values()))
    numbers["GemmaPlainInvalidCount"] = str(invalid)
    numbers["GemmaPlainFencedCount"] = str(fenced)
    # Qwen, plain: scenarios with identical valid replies, per session
    for (model, jm), runs in groups.items():
        if model == "Qwen" and not jm:
            per = []
            for run in sorted(runs, key=lambda x: x["dir"].name.split("-")[-2:]):
                same = 0
                for i in held:
                    ds = {tuple(sorted(d.items())) for d in (
                        decision_of(run["server"].get((i, r["attempt"])))
                        for r in run["rows"] if r["id"] == i and r["schema_valid"] == "1") if d}
                    same += len(ds) == 1
                per.append(str(same))
            numbers["QwenPlainSameBySession"] = ", ".join(per)
    macros = "".join(f"\\newcommand{{\\{name}}}{{{value}}}\n" for name, value in sorted(numbers.items()))
    write("numbers.tex", "% Made by project/tools/make_paper.py. Do not edit by hand.\n" + macros)
    sessions = {f"{m}, {'JSON' if j else 'plain'}": len(r) for (m, j), r in groups.items()}
    print("Sessions used:", sessions)


if __name__ == "__main__":
    main()
