/* Controller C: the remote LLM, reached through the laptop server over Wi-Fi.
 * Outcomes, timing and fallback follow policy.md, Part 4. */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#include "controllers.h"

typedef enum {
    C_VALID_ON_TIME = 0,
    C_INVALID_COMMAND,
    C_LATE,
    C_TRANSPORT_FAILURE,
} c_outcome_t;

typedef struct {
    c_outcome_t outcome;
    bool fallback;
    bool schema_valid;
    command_t reply;      /* the model's command, when schema_valid */
    command_t driven;     /* what the outputs were set to */
    int64_t reply_us;     /* start -> complete reply (-1 if none) */
    int64_t latency_us;   /* start -> last GPIO write returned */
    int request_bytes;
    int reply_bytes;      /* -1 if none */
    int http_status;      /* -1 if none */
} c_attempt_t;

bool controller_c_wifi_connect(void);

/* One attempt: send the record, classify the outcome, drive the outputs. */
void controller_c_attempt(const record_t *r, const char *scenario_id, int attempt,
                          c_attempt_t *out);

const char *c_outcome_name(c_outcome_t o);
