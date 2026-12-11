"""Record one run of the board into its own folder and write its report.

    python capture.py MODEL LABEL        e.g. capture.py gemma heldout-s2

Needs pyserial. Restarts the board, stops after the final summary line, and
fills results/MODEL/LABEL-date-time/ (see results/README.md).
"""
import datetime
import json
import sys
import time
from pathlib import Path

import serial

import analyze

PORT = "COM3"
BAUD = 115200
RESULTS = Path(__file__).resolve().parents[1] / "results"
MODELS = ("qwen", "gemma")


def main():
    if len(sys.argv) < 3:
        sys.exit("Give the model and a label, for example:  capture.py gemma heldout-s2")
    model = sys.argv[1].lower()
    label = sys.argv[2].lower()
    if model not in MODELS:
        sys.exit(f"The model must be one of: {', '.join(MODELS)}")
    port = sys.argv[3] if len(sys.argv) > 3 else PORT
    started = datetime.datetime.now()
    run_dir = RESULTS / model / f"{label}-{started:%Y%m%d-%H%M%S}"

    try:
        ser = serial.Serial(port, BAUD, timeout=1)
    except serial.SerialException as e:
        sys.exit(f"Could not open {port}. Is the VS Code monitor still open?\n{e}")
    run_dir.mkdir(parents=True)
    csv_path = run_dir / "esp32.csv"
    full_path = run_dir / "full.txt"

    # Restart the board so the run starts from the beginning.
    ser.setDTR(False)
    ser.setRTS(True)
    time.sleep(0.2)
    ser.setRTS(False)

    count = 0
    finished = False
    with csv_path.open("w", encoding="utf-8", newline="\n") as csv_file, \
            full_path.open("w", encoding="utf-8", newline="\n") as full_file:
        try:
            while True:
                raw = ser.readline()
                if not raw:
                    continue
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                print(line, flush=True)
                full_file.write(line + "\n")
                full_file.flush()
                if line.startswith("C,"):
                    csv_file.write(line + "\n")
                    csv_file.flush()
                    if not line.startswith("C,id,"):
                        count += 1
                if line.startswith("Compliant with the policy"):
                    finished = True
                    break
                if "CONTROLLER C SKIPPED" in line:
                    break
        except KeyboardInterrupt:
            print("\nStopped by you.")
    ser.close()

    # Put the server's entries of this run in the folder, then make the report.
    entries = analyze.save_server_log(run_dir)
    server_models = sorted({e["model"] for e in entries})
    info = {
        "model_folder": model,
        "label": label,
        "started": started.isoformat(timespec="seconds"),
        "ended": datetime.datetime.now().isoformat(timespec="seconds"),
        "attempts": count,
        "finished_normally": finished,
        "server_models": server_models,
        "server_json_mode": sorted({bool(e.get("json_mode")) for e in entries}),
        "server_entries": len(entries),
    }
    (run_dir / "run-info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")

    if count:
        try:
            analyze.report(run_dir)
        except Exception as e:  # the raw data is saved even if the report fails
            print(f"\nThe report could not be made ({e}). The data is saved.")

    print(f"\nSaved {count} attempts in {run_dir}")
    if not finished:
        print("WARNING: the run did not finish normally. It is kept and will be "
              "listed as incomplete.")
    if not entries:
        print("WARNING: no server log entries found for this run. Was the server running?")
    elif any(model not in m for m in server_models):
        print(f"WARNING: you named the model '{model}', but the server answered with "
              f"{', '.join(server_models)}. Check which model the server was started with.")


if __name__ == "__main__":
    main()
