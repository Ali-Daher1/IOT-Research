"""Laptop server for Controller C.

Receives one input record from the ESP32, sends it with the policy text to the
model through OpenRouter, checks the reply strictly, and returns the result.
Standard library only.

    python server.py [--model NAME] [--json-mode] [--provider NAME] [--selftest]
"""
import argparse
import datetime
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # the Research folder
POLICY_FILE = ROOT / "policy.md"
SCENARIO_FILE = ROOT / "scenarios-v0.3.jsonl"
KEY_FILE = ROOT / "answer-key-v0.3.jsonl"
CONFIG_FILE = HERE / "config.json"
SECRETS_FILE = HERE / "secrets.env"
LOG_DIR = HERE / "logs"

OUTPUT_KEYS = ("fan", "light", "alarm")


def load_config():
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


def load_api_key():
    """Read the key from the environment, or from secrets.env next to this file."""
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key and SECRETS_FILE.exists():
        for line in SECRETS_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("OPENROUTER_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key or "PASTE" in key:
        sys.exit(
            "No API key found.\n"
            f"Open {SECRETS_FILE}\n"
            "and replace PASTE_YOUR_KEY_HERE with your OpenRouter key."
        )
    return key


def load_policy_version():
    first = POLICY_FILE.read_text(encoding="utf-8").splitlines()[0]
    return first.split("Draft")[-1].strip() if "Draft" in first else first.strip("# ")


def load_system_prompt():
    """Part 1 text from "You control three outputs" to the end of the Response
    paragraph, with the "> " quote markers removed (policy.md, Part 2)."""
    lines = POLICY_FILE.read_text(encoding="utf-8").splitlines()
    begin = next(i for i, s in enumerate(lines) if "BEGIN POLICY" in s)
    end = next(i for i, s in enumerate(lines) if "END POLICY" in s)
    text = []
    for s in lines[begin + 1:end]:
        if s.startswith("> "):
            text.append(s[2:])
        elif s.strip() == ">":
            text.append("")
        else:
            text.append(s)
    prompt = "\n".join(text).strip()
    if not prompt.startswith("You control three outputs"):
        sys.exit("Could not find the policy text in policy.md (Part 1).")
    return prompt


def _no_duplicate_keys(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate keys")
    return dict(pairs)


def check_reply(text):
    """Return (valid, command, reason). Valid: the whole reply is exactly one
    JSON object with the keys fan, light, alarm, each "on" or "off". Never repaired."""
    if text is None:
        return False, None, "empty reply"
    try:
        obj = json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except ValueError as e:
        return False, None, f"not valid JSON ({e})"
    if not isinstance(obj, dict):
        return False, None, "not a JSON object"
    if set(obj.keys()) != set(OUTPUT_KEYS):
        return False, None, "wrong keys"
    for k in OUTPUT_KEYS:
        if obj[k] not in ("on", "off"):
            return False, None, f"bad value for {k}"
    return True, {k: obj[k] for k in OUTPUT_KEYS}, ""


class Decider:
    def __init__(self, model, cfg, api_key, api_url=None, json_mode=False, provider=None):
        self.model = model
        self.json_mode = json_mode
        self.provider = provider
        self.cfg = cfg
        self.api_key = api_key
        self.api_url = api_url or cfg["api_url"]
        self.system_prompt = load_system_prompt()
        self.policy_version = load_policy_version()
        self.lock = threading.Lock()
        LOG_DIR.mkdir(exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        safe = model.replace("/", "_").replace(":", "_")
        if json_mode:
            safe += "-jsonmode"
        self.log_path = LOG_DIR / f"attempts-{stamp}-{safe}.jsonl"

    def decide(self, record_text, scenario_id="", attempt="", esp_request_bytes=0):
        """Ask the LLM about one record. Returns (http_status, reply_bytes)."""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": record_text},
            ],
            "temperature": self.cfg["temperature"],
            "max_tokens": self.cfg["max_tokens"],
        }
        if self.cfg.get("disable_reasoning"):
            payload["reasoning"] = {"enabled": False}
        if self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        if self.provider:
            payload["provider"] = {"order": [self.provider], "allow_fallbacks": False}
        api_request = json.dumps(payload).encode("utf-8")

        log = {
            "time": datetime.datetime.now().isoformat(timespec="milliseconds"),
            "policy_version": self.policy_version,
            "model": self.model,
            "json_mode": self.json_mode,
            "provider_requested": self.provider,
            "provider": None,
            "model_answered": None,
            "generation_id": None,
            "scenario_id": scenario_id,
            "attempt": attempt,
            "record": record_text,
            "bytes_esp_to_laptop": esp_request_bytes,
            "bytes_laptop_to_api": len(api_request),
            "bytes_api_to_laptop": None,
            "bytes_laptop_to_esp": None,
            "api_seconds": None,
            "status": None,
            "reason": "",
            "raw_reply": None,
            "command": None,
            "usage": None,
        }

        req = urllib.request.Request(
            self.api_url,
            data=api_request,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )
        t0 = time.monotonic()
        api_body = None
        try:
            with urllib.request.urlopen(req, timeout=self.cfg["provider_timeout_s"]) as resp:
                api_body = resp.read()
        except urllib.error.HTTPError as e:
            log["status"] = "provider_error"
            log["reason"] = f"HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}"
        except Exception as e:  # timeout, no internet, DNS failure, ...
            log["status"] = "provider_error"
            log["reason"] = f"{type(e).__name__}: {e}"
        log["api_seconds"] = round(time.monotonic() - t0, 3)

        if api_body is not None:
            log["bytes_api_to_laptop"] = len(api_body)
            try:
                data = json.loads(api_body)
                if isinstance(data, dict):
                    # provider that served this request
                    log["provider"] = data.get("provider")
                    log["model_answered"] = data.get("model")
                    log["generation_id"] = data.get("id")
                if "error" in data:
                    raise KeyError(f"provider said: {str(data['error'])[:300]}")
                text = data["choices"][0]["message"]["content"]
                log["usage"] = data.get("usage")
            except (ValueError, KeyError, IndexError, TypeError) as e:
                log["status"] = "provider_error"
                log["reason"] = f"unexpected provider response: {e}"
            else:
                log["raw_reply"] = text
                valid, command, reason = check_reply(text)
                log["status"] = "ok" if valid else "invalid"
                log["reason"] = reason
                log["command"] = command

        if log["status"] == "ok":
            reply = {"status": "ok", **log["command"]}
            http_status = 200
        elif log["status"] == "invalid":
            reply = {"status": "invalid"}
            http_status = 200
        else:
            reply = {"status": "provider_error"}
            http_status = 502
        reply_bytes = json.dumps(reply, separators=(",", ":")).encode("utf-8")
        log["bytes_laptop_to_esp"] = len(reply_bytes)

        with self.lock:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(log) + "\n")
        print(
            f"{log['time'][11:]}  {scenario_id or '-':4} #{attempt or '-':3} "
            f"{log['status']:14} {log['api_seconds']:6.2f}s  {str(log['provider'] or '-'):12} "
            f"{log['raw_reply'] if log['status'] != 'provider_error' else log['reason']}",
            flush=True,
        )
        return http_status, reply_bytes, log


def make_handler(decider):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, status, body):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # lets you test the connection from a browser
            self._send(200, b'{"status":"server is running"}')

        def do_POST(self):
            if self.path.split("?")[0] != "/decide":
                self._send(404, b'{"status":"not_found"}')
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            status, reply, _ = decider.decide(
                body.decode("utf-8", "replace"),
                scenario_id=self.headers.get("X-Scenario-Id", ""),
                attempt=self.headers.get("X-Attempt", ""),
                esp_request_bytes=len(body),
            )
            self._send(status, reply)

        def log_message(self, fmt, *args):  # keep the terminal quiet
            pass

    return Handler


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no data is sent
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def selftest(decider):
    """Send the 10 development scenarios straight to the LLM, without the ESP32."""
    key = {}
    for line in KEY_FILE.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            key[row["id"]] = row["expected"]
    right = 0
    total = 0
    for line in SCENARIO_FILE.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        s = json.loads(line)
        if s["split"] != "development":
            continue
        i = s["input"]
        record = json.dumps(
            {k: i[k] for k in ("temperature_c", "humidity_pct", "light_pct", "occupied")}
        )
        _, _, log = decider.decide(record, scenario_id=s["id"], attempt="selftest")
        total += 1
        ok = log["status"] == "ok" and log["command"] == key[s["id"]]
        right += ok
        print(f"        expected {json.dumps(key[s['id']])}  ->  {'CORRECT' if ok else 'WRONG'}")
    print(f"\nSELFTEST: {right} of {total} development scenarios correct.")
    print(f"Log saved in {decider.log_path}")


def main():
    cfg = load_config()
    ap = argparse.ArgumentParser(description="Laptop server for Controller C")
    ap.add_argument("--model", default=cfg["default_model"])
    ap.add_argument("--port", type=int, default=cfg["port"])
    ap.add_argument("--api-url", default=None, help="only for testing with a fake LLM")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--json-mode", action="store_true",
                    help="secondary condition: ask the provider for a JSON object")
    ap.add_argument("--provider", default=None,
                    help="use only this OpenRouter provider (default: OpenRouter chooses)")
    args = ap.parse_args()

    api_key = "test" if args.api_url else load_api_key()
    decider = Decider(args.model, cfg, api_key, args.api_url, args.json_mode, args.provider)
    print(f"Policy version : {decider.policy_version}")
    print(f"Model          : {args.model}")
    print(f"JSON mode      : {'ON (secondary condition)' if args.json_mode else 'off (main condition)'}")
    print(f"Provider       : {args.provider or 'chosen by OpenRouter (logged for every attempt)'}")
    print(f"Prompt length  : {len(decider.system_prompt)} characters")
    print(f"Log file       : {decider.log_path}")

    if args.selftest:
        selftest(decider)
        return

    server = ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(decider))
    print(f"\nServer is running. In the ESP32 settings.h use:")
    print(f'    #define SERVER_URL "http://{lan_ip()}:{args.port}/decide"')
    print("Press Ctrl+C to stop.\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
