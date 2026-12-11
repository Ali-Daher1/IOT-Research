/* Settings you fill in yourself. Change the values between the quotes.
 * Copy this file to settings.h (same folder) and edit settings.h.
 * settings.h is listed in .gitignore, so your password is never published.
 * The run values below are the ones used for every held-out run in the paper. */
#pragma once

/* ---- Wi-Fi: your home network name and password ---- */
#define WIFI_SSID      "YOUR_WIFI_NAME"
#define WIFI_PASSWORD  "YOUR_WIFI_PASSWORD"

/* ---- Laptop server: copy the line that server.py prints when it starts ---- */
#define SERVER_URL "http://YOUR_LAPTOP_IP:8080/decide"

/* ---- Controller C run ---- */
/* Which scenarios to send: 0 = the 10 development ones (pilot),
 *                          1 = the 30 held-out ones (the real test). */
#define C_RUN_HELD_OUT            1

/* How many times each scenario is sent. Use 1 for a first try.
 * The pilot and the real test both use 10 (policy.md, Parts 4 and 8). */
#define C_ATTEMPTS_PER_SCENARIO   10

/* Deadline D in milliseconds. 0 means no deadline, which is what the pilot
 * uses. D is computed from the pilot and fixed before the real test. */
#define C_DEADLINE_MS             1700

/* Hard cutoff H in milliseconds (confirmed: 30 s). */
#define C_CUTOFF_MS               30000

/* Pause between two attempts, in milliseconds. */
#define C_GAP_MS                  1000

/* Order of the questions: 0 = always the same order (used in the first runs),
 *                         1 = a new random order in every round. */
#define C_RANDOM_ORDER            1
