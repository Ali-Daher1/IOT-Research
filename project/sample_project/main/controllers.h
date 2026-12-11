/* Controllers A and B for the EECE 625 project (policy.md, Parts 3 and 5). */
#pragma once
#include <stdbool.h>
#include <stdint.h>

/* Sensor values in integer tenths (243 = 24.3). has_* is false for null. */
typedef struct {
    bool has_t;
    int16_t t10;
    bool has_h;
    int16_t h10;
    bool has_l;
    int16_t l10;
    bool has_occ;
    bool occ;
} record_t;

typedef struct {
    bool fan;
    bool light;
    bool alarm;
} command_t;

/* B: the full policy. A: thresholds only. */
command_t controller_b(const record_t *r);
command_t controller_a(const record_t *r);

static inline bool command_equal(command_t x, command_t y)
{
    return x.fan == y.fan && x.light == y.light && x.alarm == y.alarm;
}
