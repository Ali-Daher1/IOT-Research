# Remote LLM vs. Rule-Based Decisions on an ESP32

Code and data for the EECE 625 project paper (Ali Daher, American University of
Beirut, December 2026).

An ESP32 switches three outputs (fan, light, alarm) from four inputs
(temperature, humidity, light level, occupancy). Three controllers follow the
same policy on the same replayed input records:

- **A**: thresholds only, in C on the ESP32
- **B**: the full policy, in C on the ESP32
- **C**: a remote language model, reached through a laptop server and
  OpenRouter, with a 1700 ms deadline and a fallback command
  (fan off, light off, alarm on)

## Contents

| Path | What it is |
|---|---|
| `policy.md` | The policy (v0.3.2). The server sends its Part 1 text to the model |
| `scenarios-v0.3.jsonl` | 40 input records (10 development, 30 held-out) |
| `answer-key-v0.3.jsonl` | Expected command for every record |
| `project/sample_project/` | ESP-IDF firmware |
| `project/server/` | Laptop server |
| `project/tools/` | Scripts to record a run and compute the results |
| `project/results/` | Logs of every run |

## Requirements

- Adafruit HUZZAH32 (ESP32), ESP-IDF 6.1.0
- Python 3.10; `matplotlib` 3.10.3 for the analysis, `pyserial` 3.5 for recording
- An OpenRouter API key
- Models: `qwen/qwen3.5-9b`, `google/gemma-4-26b-a4b-it`
  (temperature 0, max 200 output tokens, reasoning off)

## Wiring

| Part | HUZZAH32 pin / GPIO |
|---|---|
| DHT22 data | A5 / GPIO4 |
| Light module, analog out | A2 / GPIO34 |
| PIR signal | 27 / GPIO27 |
| Green LED (fan) | A1 / GPIO25 |
| Yellow LED (light) | A0 / GPIO26 |
| Red LED (alarm) | 21 / GPIO21 |

Each LED goes through a series resistor to ground. The runs replay records
stored in the firmware, so the sensors are only needed for live mode.

## Setup

1. Copy `project/sample_project/main/settings.example.h` to `settings.h` and
   set the Wi-Fi name, the password and the laptop address.
2. Copy `project/server/secrets.example.env` to `secrets.env` and add the
   OpenRouter key.

Both files are in `.gitignore`.

## Running

The laptop and the ESP32 must be on the same network.

1. Start the server, in `project/server`:

       python server.py --model qwen/qwen3.5-9b

   Use `--model google/gemma-4-26b-a4b-it` for Gemma and add `--json-mode` for
   the JSON-mode condition. `python server.py --selftest` tests the server
   without the board.

2. Build and flash, in `project/sample_project`:

       idf.py build flash

3. Record the run, in `project/tools` (close any serial monitor first):

       python capture.py qwen heldout-s1

   One run is 30 scenarios x 10 attempts. It is saved in
   `project/results/<model>/<label>-<date>-<time>/`:

   | File | Content |
   |---|---|
   | `esp32.csv` | one line per Controller C attempt |
   | `full.txt` | everything the board printed, including A/B timing |
   | `server.jsonl` | server log: raw reply, provider, byte counts |
   | `run-info.json` | model, label, start and end time |

## Results

In `project/tools`:

    python analyze.py        # report for one run (default: the newest)
    python summarize.py      # summary of all held-out runs
    python make_paper.py     # tables, figures and numbers used in the paper

The numbers in the paper are computed from the logs in `project/results` with a
fixed bootstrap seed, so they can be recomputed exactly. New runs will not
return identical model replies, because the models and providers behind
OpenRouter change; `server.py --provider NAME` pins one provider.

Notes on the data:

- `gemma/heldout-s3-20261209-160805` is a run that could not reach the server.
  It is incomplete and the scripts skip it.
- In `full.txt`, the Wi-Fi name and MAC addresses were replaced by placeholders.
