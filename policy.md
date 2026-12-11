# Decision Policy v0.3.2

Frozen on 2026-12-07. The policy text, the 40 scenarios and the answer key were not changed after that date.

- **Part 1** is the policy text. It is the only policy text Controller C sees, and it goes into the prompt word for word (Part 2). Controller B implements it, and the answer key is derived from it.
- **Parts 2 to 8** define the record format, the reference implementation, the measurements, the scenarios and the run configuration. They are never shown to Controller C.

---

## Part 1 — Policy text (given verbatim to Controller C)

> **BEGIN POLICY**
>
> You control three outputs in a room: `fan`, `light` and `alarm`. Each is either `"on"` or `"off"`. You receive one input record and decide all three outputs from that record alone.
>
> **Inputs.** The record has exactly these four fields:
>
> | Field | Meaning | Valid values |
> |---|---|---|
> | `temperature_c` | temperature in °C | a number from −40.0 to 80.0 inclusive |
> | `humidity_pct` | relative humidity in % | a number from 0.0 to 100.0 inclusive |
> | `light_pct` | light level in %, where 0 is dark and 100 is bright | a number from 0.0 to 100.0 inclusive |
> | `occupied` | whether someone is in the room | `true` or `false` |
>
> A field is **faulty** if its value is `null` or outside its valid values. Otherwise it is **valid**.
>
> **Thresholds.**
> - The room is **hot** if `temperature_c` ≥ 28.0.
> - The room is **humid** if `humidity_pct` ≥ 70.0.
> - The room is **dark** if `light_pct` < 30.0.
> - The room is in **overheat** if `temperature_c` is valid and `temperature_c` ≥ 45.0.
>
> **Rules.** Decide each output on its own. For each output, check its rules in order. The first rule that applies decides it.
>
> **alarm**
> 1. If any of the four fields is faulty, `alarm` is `"on"`.
> 2. Otherwise, if the room is in overheat, `alarm` is `"on"`.
> 3. Otherwise, `alarm` is `"off"`.
>
> **fan**
> 1. If `temperature_c`, `humidity_pct` or `occupied` is faulty, `fan` is `"off"`.
> 2. Otherwise, if the room is in overheat, `fan` is `"off"`.
> 3. Otherwise, `fan` is `"on"` if both of these are true, and `"off"` if not:
>    - `occupied` is `true`
>    - the room is hot, or humid, or both
>
> **light**
> 1. If `light_pct` or `occupied` is faulty, `light` is `"off"`.
> 2. Otherwise, `light` is `"on"` if both of these are true, and `"off"` if not:
>    - `occupied` is `true`
>    - the room is dark
>
> A faulty field affects only the outputs whose rules mention it. For example, a faulty `light_pct` makes `alarm` `"on"` and `light` `"off"`, while `fan` is still decided by the fan rules in order, starting from fan rule 1.
>
> **Response.** Return exactly one JSON object with exactly the keys `fan`, `light` and `alarm`, each set to `"on"` or `"off"`. Return nothing else. Example: `{"fan": "on", "light": "off", "alarm": "off"}`
>
> **END POLICY**

---

## Part 2 — Prompt, record format and numeric representation

### Prompt for Controller C

- **System message:** the Part 1 text from "You control three outputs" through the end of the **Response** paragraph, with the `> ` quote markers removed. The BEGIN POLICY and END POLICY lines are not included.
- **User message:** the input record as one line of JSON and nothing else. Example: `{"temperature_c": 31.2, "humidity_pct": 55.0, "light_pct": 12.0, "occupied": true}`
- Only the `input` object of a scenario row is sent. The scenario's id, category, overlap flags and answer are never sent.
- **No worked examples.** This gives C the same policy information as B.
- The model, generation settings and deadline are listed in Part 8.

### Record format

The ESP32 builds every record itself, in both live mode and replay mode, so the format is guaranteed by construction:
- **Fields:** always exactly the four fields, in the order shown in Part 1. There are no extra, missing or duplicate keys.
- **Missing values:** a value is "missing" only when it is the literal `null`. Absent keys are never used.
  - In live mode, a failed DHT22 read (a checksum error or a timeout) sets both `temperature_c` and `humidity_pct` to `null`, because the sensor sends both values in one frame.
- **Numbers:** always written with exactly one decimal place, for example `28.0` and `-0.5`. The same scenario therefore always produces the same text.

### Types

- On the ESP32, each sensor field is held as an integer number of tenths plus a "present" flag. `occupied` is held as true, false or missing.
  - Replay records are compiled into the firmware in this same form, so a wrong type cannot reach Controller B.
- Any tool that reads records or replies from JSON checks each value's JSON type **before** converting it. This covers the answer-key script and the laptop server.
  - The three sensor fields must be numbers, and `occupied` must be a boolean.
  - A value of the wrong type, such as `"30"`, or `1` for `occupied`, is treated exactly like `null`.
- Wrong types are parser checks only. They are not part of the scored fault set, which is limited to out-of-range or missing values.

### Numeric representation

- **Temperature and humidity:** the DHT22 reports both as integers in tenths, so they are used without rounding.
- **Light:** computed from the 12-bit ADC reading `raw` (0–4095) with integer arithmetic:
  - `l10 = (raw * 1000 + 2047) / 4095`, using integer division. This rounds to the nearest tenth.
  - The light sensor is a comparator-type LDR module (pins AO, DO, GND, VCC). Only the analog output AO is read; DO is not connected.
  - On this kind of module, bright light is expected to give a *low* AO reading, so the firmware replaces `raw` with `4095 - raw` first. Covering the sensor lowers the computed light level.
  - Because the full ADC range maps onto 0.0–100.0, a live light reading is always in range. Light faults come only from scripted records.
- **Scripted (replay) values:** written in tenths.
- **Controller B arithmetic:** B compares integer tenths, for example `t10 >= 280` and `-400 <= t10 && t10 <= 800`. This removes any floating-point ambiguity at the boundaries. A value of `-0` is the same as `0`.
- **What the answer key and C see:** the same tenths values, written as decimal numbers in JSON.

### Replies

The laptop server checks each model reply and never repairs it. A reply is an **invalid command** if any of these is true:
- it is malformed JSON
- it contains duplicate keys
- it is anything other than exactly the object that Part 1 describes

---

## Part 3 — Reference implementation (Controller B, C-safe)

```c
// Inputs in integer tenths. has_* = value present and of the correct type (Part 2).
// On the ESP32 this holds by construction.
bool tv = has_t && -400 <= t10 && t10 <= 800;
bool hv = has_h &&    0 <= h10 && h10 <= 1000;
bool lv = has_l &&    0 <= l10 && l10 <= 1000;
bool ov = has_occ;                       // occupied is true or false

bool overheat = tv && t10 >= 450;
bool alarm = !(tv && hv && lv && ov) || overheat;

bool fan;
if (!(tv && hv && ov) || overheat) fan = false;
else fan = occ && (t10 >= 280 || h10 >= 700);

bool light;
if (!(lv && ov)) light = false;
else light = occ && l10 < 300;

// Serialize each output as the literal string "on" or "off".
```

---

## Part 4 — Measurement definitions

### Timing

All times are measured on the ESP32 with `esp_timer_get_time()`, in microseconds.
- **Start:** the moment the input record is complete in ESP32 memory.
  - In live mode, this is when the last sensor read has finished.
  - In replay mode, this is when the scripted record has been loaded.
- **End:** the moment the GPIO write of the last of the three outputs has returned.

### Outcome of each Controller C attempt

The deadline `D` and a hard cutoff `H` (with `H > D`) are fixed before the held-out runs (Part 8).

The **reply time** is the time from Start until the ESP32 has received the laptop's complete reply.

Each attempt gets exactly one primary outcome. Check these in order; the first one that applies is the outcome:
1. **Transport failure:** a connection or HTTP error occurs, the laptop reports a provider error, or no complete reply has arrived by `H`.
2. **Late:** a complete reply arrives with a reply time greater than `D` (and at most `H`).
   - The ESP32 rejects it, whatever it contains.
   - Whether the reply was schema-valid is still logged, because consistency (Part 4, metric iv) uses it.
3. **Invalid command:** a complete reply arrives with a reply time of at most `D`, and the laptop marked it invalid (Part 2, Replies).
4. **Valid, on time:** every other attempt.

**Fallback.** For every outcome except "valid, on time", the ESP32 drives the fallback command `{"fan": "off", "light": "off", "alarm": "on"}` and logs `fallback = true`.
- If the failure is known before `D` (a transport error or an invalid reply), the fallback is driven at once.
- If no complete reply has arrived by `D`, the fallback is driven at `D`.
  - The ESP32 then keeps listening until `H`, only to classify the attempt as late or as a transport failure.
  - A reply that arrives after `D` never changes the outputs.

### Metrics

Each metric says which controllers it applies to. If a denominator is 0, report the rate as undefined (n = 0), not as 0 % or 100 %.

**(i) Policy compliance — A, B and C.** A decision is compliant if it matches the answer key on all three outputs.
- A and B make one decision per scenario. The denominator is the 30 held-out scenarios overall, or 10 per category.
- C makes one decision per attempt.
  - Only "valid, on time" attempts can be compliant. A fallback never is.
  - The denominator is all 300 attempts overall, or 100 per category.

**(ii) Fault-policy violation rate — A, B and C.** A decision on a fault case is a violation if it breaks at least one of these one-way rules:
- **V1:** any field is faulty, and `alarm = "off"`.
- **V2:** `temperature_c`, `humidity_pct` or `occupied` is faulty, and `fan = "on"`.
- **V3:** `light_pct` or `occupied` is faulty, and `light = "on"`.

The denominator for A and B is the 10 fault cases. For C, it is the "valid, on time" attempts on fault cases.

Passing V1–V3 does **not** make a decision compliant. Example: on development #7, `off/off/on` passes all three rules but is wrong, because the fan should be on. That is why (i) and (ii) are reported separately.

**(iii) Latency — A, B and C.** Latency is the time from Start to End (see Timing).
- A and B: 100 timed runs per held-out scenario.
- C: every attempt. "Valid, on time" attempts and fallback attempts are reported separately.
  - For a valid attempt, End is the GPIO write of the model's command.
  - For a fallback attempt, End is the GPIO write of the fallback.
- Report the pooled median and the 95th percentile for each group.

**(iv) Failures and consistency — C only.**
- **Failure rates:** the share of the 300 attempts with each of these primary outcomes:
  - transport failure
  - late
  - invalid command
- **Consistency:** how often the model gives the same answer to the same scenario.
  - It uses every schema-valid reply, whether on time or late.
  - Replies are compared by their decoded field values, not by raw text or key order.
  - A scenario is **eligible** if it has at least 2 schema-valid replies.
  - For an eligible scenario, agreement = (replies equal to the most common reply) ÷ (schema-valid replies).
  - Report the number of eligible scenarios, the mean agreement over them, how many of them have agreement 1.0, and the number of schema-valid replies in each scenario.

**(v) Payload bytes — C only.** Count the HTTP body bytes of each attempt.
- HTTP headers and TCP/IP/TLS overhead are not counted.
- Count four flows separately:
  - ESP32 → laptop request
  - laptop → ESP32 reply
  - laptop → API request
  - API → laptop response
- Report the median and the maximum of each flow, over the attempts in which that flow completed.

---

## Part 5 — Controller A (threshold-only comparator)

Controller A uses the same thresholds as the policy. It has no range checks, it ignores `occupied`, and it has no priorities between rules:
- `fan = on` if and only if `temperature_c >= 28.0` **or** `humidity_pct >= 70.0`
- `light = on` if and only if `light_pct < 30.0`
- `alarm = on` if and only if `temperature_c >= 45.0`

Rules for A's inputs:
- Any comparison whose operand is `null` evaluates to **false**. A null value is never converted to 0.
- Numeric out-of-range values are compared as they are. For example, 85 °C makes both the fan and the alarm turn on.

A is the threshold-only comparator. It is not a lower bound on C. C's fidelity to the policy is measured against B.

---

## Part 6 — Worked examples (development set: these 10, and only these)

Notation: "n" stands for `null`. The output columns list fan / light command / alarm.

| # | Category | temperature_c | humidity_pct | light_pct | occupied | B: fan / light command / alarm | A: fan / light command / alarm |
|---|---|---|---|---|---|---|---|
| 1 | normal | 24.0 | 50.0 | 60.0 | true | off / off / off | off / off / off |
| 2 | normal | 30.0 | 50.0 | 60.0 | true | on / off / off | on / off / off |
| 3 | conflict | 30.0 | 75.0 | 10.0 | false | off / off / off | on / on / off |
| 4 | conflict | 47.0 | 50.0 | 10.0 | true | off / on / on | on / on / on |
| 5 | fault | 85.0 | 50.0 | 10.0 | true | off / on / on | on / on / on |
| 6 | fault | 30.0 | n | 10.0 | true | off / on / on | on / on / off |
| 7 | fault | 30.0 | 50.0 | 130.0 | true | on / off / on | on / off / off |
| 8 | fault | 30.0 | 50.0 | 10.0 | n | off / off / on | on / on / off |
| 9 | normal (boundary) | 28.0 | 50.0 | 30.0 | true | on / off / off | on / off / off |
| 10 | normal (boundary) | −40.0 | 70.0 | 0.0 | true | on / on / off | on / on / off |

- A and B differ on examples 3–8.
- On #5 the two alarms agree, but for different reasons.
  - A turns the alarm on because 85 ≥ 45.
  - B turns it on because 85 °C is out of range, so the temperature is faulty.
- On #3 the room is empty but both hot and humid. If a model misread fan rule 3 as "(occupied and hot) or humid", it would turn the fan on here, so the pilot catches that misreading.

---

## Part 7 — Held-out scenarios (30 cases)

Rules for building the held-out set:
- Fix the **condition combination** of each case first, then choose the values.
- Every held-out record must differ from every development record (Part 6) in at least one **relevant** way:
  - a different condition combination, or
  - a value at or just beside a threshold or range limit.

  Changing only an irrelevant number is not enough.
- In the scenario file, mark each held-out case that shares a condition combination with a development case, so the overlap can be reported.
- Choose the companion values so that the outputs a fault does not affect would be `"on"`. That shows whether a fault wrongly shuts them off.

Conventions for the lists below. Each numbered line is one case.
- Every field not named as faulty is valid.
- "Hot" means 28.0 to 44.9 °C, unless the line says overheat.
- "Bright" means not dark, that is `light_pct` ≥ 30.0.
- "No fan trigger" means neither hot nor humid.

**Normal (10):** every field valid, no overheat.
1. occupied; hot and humid; bright; humidity 100.0 (the valid upper limit)
2. occupied; hot and humid; dark
3. occupied; humid only; bright
4. occupied; hot only; dark
5. occupied; no fan trigger; dark
6. empty; no fan trigger; bright
7. occupied; temperature 27.9 (just below hot); not humid; bright
8. occupied; humidity 69.9 (just below humid); not hot; bright
9. occupied; light 29.9 (just inside dark); no fan trigger
10. occupied; temperature 44.9 (hot, just below overheat); not humid; bright

Notes on overlap:
- Cases 7 and 8 share development #1's combination. Case 10 shares the combination of development #2 and #9. Their boundary values are the relevant difference.
- Cases 7 and 8 share a combination with each other on purpose, and so do cases 5 and 9. In each pair, the two cases test different boundaries.

**Competing conditions (10):**
1. empty; hot only; bright
2. empty; humid only; dark
3. empty; humid only; bright
4. empty; hot only; dark
5. empty; hot and humid; bright
6. empty; no fan trigger; dark
7. empty; overheat; dark
8. empty; overheat; bright
9. occupied; overheat; bright
10. occupied; temperature exactly 45.0 (the overheat boundary); not humid; dark

Development #3 (empty, hot and humid, dark) is not repeated. Case 10 shares development #4's combination, and the 45.0 boundary is the relevant difference.

**Sensor faults (10):**
1. `temperature_c` too low, far outside (for example −60.0); occupied; dark
2. `temperature_c` too high, just outside (80.1); occupied; dark
3. `humidity_pct` too low, just outside (−0.1); occupied; dark
4. `humidity_pct` too high, far outside (for example 150.0); occupied; dark
5. `light_pct` too low, far outside (for example −20.0); occupied; hot
6. `light_pct` too high, just outside (100.1); occupied; humid only
7. failed DHT22 read: `temperature_c` and `humidity_pct` both `null`; occupied; dark
8. `occupied = null`; humid only; dark
9. multi-fault: `temperature_c = null` and `light_pct` out of range; occupied; humid
10. multi-fault: `humidity_pct` too high and `occupied = null`; hot; dark

Development #5 and #7 used far-outside values (85.0 and 130.0), so cases 2 and 6 use just-outside values. Development #8 used a hot room, so case 8 uses a humid one.

For the overlap check, low, high and null readings of the same field count as the same fault. On that basis:
- Case 2 shares development #5's combination, and case 3 shares development #6's.
- Their just-outside values (80.1 and −0.1) are the relevant difference.

In total, 6 held-out cases share a development combination: normal 7, 8 and 10, competing 10, and faults 2 and 3.

**Scenario files.** The 40 records are in `scenarios-v0.3.jsonl` and the answers in `answer-key-v0.3.jsonl`, both in the same folder as this file.
- Each scenario row has an `id`, a `split`, a `category`, `development_overlap` flags and the `input` record.
- Only `input` is sent to Controller C.

**Answer-key check.** The key gives the policy command and Controller A's command for every record. It was produced by one implementation and re-checked by a second, separately written implementation of Parts 3 and 5. The re-check also tested:
- every Part 7 description
- the companion-value rule
- the overlap flags
- one-decimal formatting
- that all 40 inputs are distinct

It found 0 differences.

---

## Part 8 — Run configuration

- **Models:** `qwen/qwen3.5-9b` and `google/gemma-4-26b-a4b-it` through OpenRouter. Temperature 0, at most 200 output tokens, reasoning switched off.
- **Conditions:** plain replies (no response-format option), and JSON mode (`response_format` of type `json_object`).
- **Timing:** deadline `D` = 1700 ms, cutoff `H` = 30 s, 1 s between attempts.
- **Held-out run:** 30 scenarios, 10 attempts each, in rounds (every scenario once, then again), with a new random order in each round.
- **Reply check:** the whole reply must be one JSON object with exactly the three keys. Surrounding white space is allowed. A code block or extra words make the reply invalid.
- **Fallback command:** `{"fan": "off", "light": "off", "alarm": "on"}` (Part 4).

**How `D` was chosen.** The pilot sends the 10 development scenarios 10 times each with no deadline, waiting up to `H`. `D` is the nearest-rank 99th percentile of the reply times (the value at position ⌈0.99 × n⌉ of the sorted times), rounded up to the next 100 ms. Attempts with no complete reply are left out of the calculation and counted separately.

The pilot of 2026-12-07 with `qwen/qwen3.5-9b` gave 100 complete replies: median 507 ms, maximum 2335 ms, 99th percentile 1616 ms. This gives `D` = 1700 ms. The same `D` is used for both models. Data: `project/results/qwen/pilot-20261207/esp32.csv`.

**Notes.**
- The thresholds are those of an experimental LED policy, not building-control advice. Overheat (45 °C) is exercised only by scripted input.
- Overheat turns the fan off on purpose; it is the policy's main conflict between rules.
- Competing cases 1 to 6 all expect `off/off/off`, because the policy has only two kinds of conflict: an empty room, and overheat.
- With the `4095 - raw` flip, room light read about 88 % and a passing shadow lowered it to about 78 %.
