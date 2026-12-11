/* Copy this file to settings.h (same folder) and fill in the Wi-Fi and server
 * values. settings.h is in .gitignore. The run values below are the ones used
 * for the held-out runs. */
#pragma once

/* Wi-Fi network name and password */
#define WIFI_SSID      "YOUR_WIFI_NAME"
#define WIFI_PASSWORD  "YOUR_WIFI_PASSWORD"

/* Laptop server: the address server.py prints when it starts */
#define SERVER_URL "http://YOUR_LAPTOP_IP:8080/decide"

/* Which scenarios to send: 0 = the 10 development ones (pilot),
 *                          1 = the 30 held-out ones (the real test). */
#define C_RUN_HELD_OUT            1

/* How many times each scenario is sent. Use 1 for a first try.
 * The pilot and the held-out runs use 10. */
#define C_ATTEMPTS_PER_SCENARIO   10

/* Deadline D in milliseconds. 0 means no deadline, which is what the pilot
 * uses. D is computed from the pilot and fixed before the real test. */
#define C_DEADLINE_MS             1700

/* Hard cutoff H in milliseconds. */
#define C_CUTOFF_MS               30000

/* Pause between two attempts, in milliseconds. */
#define C_GAP_MS                  1000

/* Order of the questions: 0 = always the same order,
 *                         1 = a new random order in every round. */
#define C_RANDOM_ORDER            1
