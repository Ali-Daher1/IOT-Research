/* Rule-based controllers (A, B) and a remote LLM (C) on an Adafruit HUZZAH32.
 * Order: replay check, A/B timing, Controller C run, live mode. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_adc/adc_oneshot.h"
#include "esp_random.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "board.h"
#include "controller_c.h"
#include "controllers.h"
#include "scenarios.h"
#include "settings.h"

static portMUX_TYPE s_dht_mux = portMUX_INITIALIZER_UNLOCKED;

/* Time in microseconds the DHT line stays at `level`, or -1 on timeout. */
static int dht_wait_while(int level, int timeout_us)
{
    int64_t start = esp_timer_get_time();
    while (gpio_get_level(PIN_DHT) == level) {
        if (esp_timer_get_time() - start > timeout_us) {
            return -1;
        }
    }
    return (int)(esp_timer_get_time() - start);
}

/* Returns 0 on success, 1 on no response, 2 on a bad checksum. */
static int dht22_read(int *t10, int *h10)
{
    uint8_t d[5] = {0};
    bool timeout = false;

    /* Start signal: hold the line low for 2 ms, then release it. */
    gpio_set_level(PIN_DHT, 0);
    esp_rom_delay_us(2000);

    portENTER_CRITICAL(&s_dht_mux);
    gpio_set_level(PIN_DHT, 1);
    if (dht_wait_while(1, 200) < 0 ||   /* sensor pulls the line low  */
        dht_wait_while(0, 200) < 0 ||   /* 80 us low                  */
        dht_wait_while(1, 200) < 0) {   /* 80 us high                 */
        timeout = true;
    }
    for (int i = 0; i < 40 && !timeout; i++) {
        if (dht_wait_while(0, 200) < 0) {
            timeout = true;
            break;
        }
        int high_us = dht_wait_while(1, 200);
        if (high_us < 0) {
            timeout = true;
            break;
        }
        /* A short high pulse (about 27 us) is 0, a long one (about 70 us) is 1. */
        d[i / 8] = (uint8_t)((d[i / 8] << 1) | (high_us > 50 ? 1 : 0));
    }
    portEXIT_CRITICAL(&s_dht_mux);

    if (timeout) {
        return 1;
    }
    if ((uint8_t)(d[0] + d[1] + d[2] + d[3]) != d[4]) {
        return 2;
    }
    *h10 = (d[0] << 8) | d[1];
    *t10 = ((d[2] & 0x7F) << 8) | d[3];
    if (d[2] & 0x80) {
        *t10 = -*t10;
    }
    return 0;
}

static const char *on_off(bool b)
{
    return b ? "on " : "off";
}

static void print_tenths(const char *name, bool has, int v10)
{
    if (has) {
        printf("%s=%s%d.%d ", name, v10 < 0 ? "-" : "", (v10 < 0 ? -v10 : v10) / 10,
               (v10 < 0 ? -v10 : v10) % 10);
    } else {
        printf("%s=null ", name);
    }
}

static void print_record(const record_t *r)
{
    print_tenths("T", r->has_t, r->t10);
    print_tenths("H", r->has_h, r->h10);
    print_tenths("L", r->has_l, r->l10);
    printf("occ=%s ", !r->has_occ ? "null" : (r->occ ? "yes" : "no"));
}

static void run_replay(void)
{
    int b_pass = 0, a_pass = 0, a_agrees_with_policy = 0;

    printf("\nREPLAY START: %d scenarios\n", SCENARIO_COUNT);
    for (int i = 0; i < SCENARIO_COUNT; i++) {
        const scenario_t *s = &SCENARIOS[i];
        command_t b = controller_b(&s->in);
        command_t a = controller_a(&s->in);
        bool b_ok = command_equal(b, s->expected);
        bool a_ok = command_equal(a, s->expected_a);
        b_pass += b_ok;
        a_pass += a_ok;
        a_agrees_with_policy += command_equal(a, s->expected);

        drive_outputs(b);
        printf("%s  ", s->id);
        print_record(&s->in);
        printf("| B fan=%s light=%s alarm=%s %s | A fan=%s light=%s alarm=%s %s\n",
               on_off(b.fan), on_off(b.light), on_off(b.alarm), b_ok ? "PASS" : "FAIL",
               on_off(a.fan), on_off(a.light), on_off(a.alarm), a_ok ? "PASS" : "FAIL");
        vTaskDelay(pdMS_TO_TICKS(300));
    }
    printf("REPLAY RESULT: B matches the answer key in %d of %d. "
           "A matches its own key in %d of %d.\n",
           b_pass, SCENARIO_COUNT, a_pass, SCENARIO_COUNT);
    printf("For the paper: A gives the policy's answer in %d of %d scenarios.\n",
           a_agrees_with_policy, SCENARIO_COUNT);
    printf("REPLAY %s\n\n", (b_pass == SCENARIO_COUNT && a_pass == SCENARIO_COUNT)
                                ? "ALL PASS" : "HAS FAILURES");
}

/* A/B timing: record loaded -> last GPIO write returned (policy.md, Part 4, iii). */
#define TIMED_RUNS 100
#define MAX_HELD_OUT 30
static uint16_t s_times[2][MAX_HELD_OUT * TIMED_RUNS];

static int compare_u16(const void *x, const void *y)
{
    return (int)*(const uint16_t *)x - (int)*(const uint16_t *)y;
}

static void run_ab_timing(void)
{
    int n = 0;

    printf("TIMING START: %d runs per held-out scenario, microseconds\n", TIMED_RUNS);
    for (int i = 0; i < SCENARIO_COUNT && n < MAX_HELD_OUT * TIMED_RUNS; i++) {
        const scenario_t *s = &SCENARIOS[i];
        if (s->id[0] == 'D') {
            continue; /* development scenarios are not timed */
        }
        for (int c = 0; c < 2; c++) { /* 0 = A, 1 = B */
            printf("T,%s,%s", c ? "B" : "A", s->id);
            for (int run = 0; run < TIMED_RUNS; run++) {
                record_t r = s->in;
                int64_t start = esp_timer_get_time();
                command_t cmd = c ? controller_b(&r) : controller_a(&r);
                drive_outputs(cmd);
                int64_t us = esp_timer_get_time() - start;
                s_times[c][n + run] = (uint16_t)(us > 65535 ? 65535 : us);
                printf(",%d", (int)us);
            }
            printf("\n");
        }
        n += TIMED_RUNS;
        vTaskDelay(1);
    }
    for (int c = 0; c < 2 && n > 0; c++) {
        qsort(s_times[c], n, sizeof(uint16_t), compare_u16);
        int p95 = s_times[c][(95 * n + 99) / 100 - 1]; /* nearest rank */
        int twice_median = s_times[c][(n - 1) / 2] + s_times[c][n / 2];
        printf("TIMING RESULT %s: %d runs, median %d.%d us, 95th percentile %d us, "
               "max %d us\n", c ? "B" : "A", n, twice_median / 2,
               (twice_median % 2) * 5, p95, s_times[c][n - 1]);
    }
    printf("\n");
}

static void run_controller_c(void)
{
    int counts[4] = {0};
    int total = 0, compliant = 0;

    if (strstr(WIFI_SSID, "PUT_YOUR") != NULL) {
        printf("CONTROLLER C SKIPPED: fill in the Wi-Fi name and password in settings.h\n\n");
        return;
    }
    if (!controller_c_wifi_connect()) {
        printf("CONTROLLER C SKIPPED: could not connect to Wi-Fi \"%s\". "
               "Check the name and password in settings.h.\n\n", WIFI_SSID);
        return;
    }

    printf("\nCONTROLLER C START: %s scenarios, %d attempt(s) each, D=%d ms, H=%d ms\n",
           C_RUN_HELD_OUT ? "held-out" : "development", C_ATTEMPTS_PER_SCENARIO,
           C_DEADLINE_MS, C_CUTOFF_MS);
    printf("Server: %s\n", SERVER_URL);
    printf("C,id,attempt,outcome,fallback,schema_valid,reply_ms,latency_ms,"
           "fan,light,alarm,compliant,request_bytes,reply_bytes,http\n");

    int order[SCENARIO_COUNT];
    int count = 0;
    for (int i = 0; i < SCENARIO_COUNT; i++) {
        bool is_development = SCENARIOS[i].id[0] == 'D';
        if (is_development != (C_RUN_HELD_OUT != 0)) {
            order[count++] = i;
        }
    }

    /* The seed is printed, so the order of every run is on record. */
    uint32_t rng = C_RANDOM_ORDER ? (esp_random() | 1u) : 0;
    printf("ORDER: %s, seed %lu\n", C_RANDOM_ORDER ? "random each round" : "fixed",
           (unsigned long)rng);

    for (int attempt = 1; attempt <= C_ATTEMPTS_PER_SCENARIO; attempt++) {
        if (C_RANDOM_ORDER) {
            for (int k = count - 1; k > 0; k--) { /* Fisher-Yates shuffle */
                rng = rng * 1664525u + 1013904223u;
                int j = (int)((rng >> 8) % (uint32_t)(k + 1));
                int tmp = order[k];
                order[k] = order[j];
                order[j] = tmp;
            }
        }
        for (int n = 0; n < count; n++) {
            const scenario_t *s = &SCENARIOS[order[n]];

            c_attempt_t a;
            controller_c_attempt(&s->in, s->id, attempt, &a);

            /* Only a valid, on-time attempt can be compliant (Part 4, i). */
            bool ok = a.outcome == C_VALID_ON_TIME && command_equal(a.driven, s->expected);
            counts[a.outcome]++;
            total++;
            compliant += ok;

            printf("C,%s,%d,%s,%d,%d,%d,%d,%s,%s,%s,%d,%d,%d,%d\n",
                   s->id, attempt, c_outcome_name(a.outcome), a.fallback, a.schema_valid,
                   (int)(a.reply_us < 0 ? -1 : a.reply_us / 1000), (int)(a.latency_us / 1000),
                   a.driven.fan ? "on" : "off", a.driven.light ? "on" : "off",
                   a.driven.alarm ? "on" : "off", ok, a.request_bytes, a.reply_bytes,
                   a.http_status);
            vTaskDelay(pdMS_TO_TICKS(C_GAP_MS));
        }
    }

    printf("CONTROLLER C RESULT: %d attempts. valid on time=%d, invalid=%d, late=%d, "
           "transport failure=%d\n",
           total, counts[C_VALID_ON_TIME], counts[C_INVALID_COMMAND], counts[C_LATE],
           counts[C_TRANSPORT_FAILURE]);
    printf("Compliant with the policy: %d of %d attempts\n\n", compliant, total);
}

static void experiment_task(void *arg)

{
    const gpio_num_t leds[3] = {PIN_LED_FAN, PIN_LED_LIGHT, PIN_LED_ALARM};
    for (int i = 0; i < 3; i++) {
        gpio_reset_pin(leds[i]);
        gpio_set_direction(leds[i], GPIO_MODE_OUTPUT);
        gpio_set_level(leds[i], 0);
    }

    gpio_reset_pin(PIN_PIR);
    gpio_set_direction(PIN_PIR, GPIO_MODE_INPUT);

    /* DHT22: open-drain with pull-up, idle high. */
    gpio_reset_pin(PIN_DHT);
    gpio_set_direction(PIN_DHT, GPIO_MODE_INPUT_OUTPUT_OD);
    gpio_set_pull_mode(PIN_DHT, GPIO_PULLUP_ONLY);
    gpio_set_level(PIN_DHT, 1);

    adc_oneshot_unit_handle_t adc;
    adc_oneshot_unit_init_cfg_t unit_cfg = {.unit_id = ADC_UNIT_1};
    ESP_ERROR_CHECK(adc_oneshot_new_unit(&unit_cfg, &adc));
    adc_oneshot_chan_cfg_t chan_cfg = {
        .atten = ADC_ATTEN_DB_12,
        .bitwidth = ADC_BITWIDTH_12,
    };
    ESP_ERROR_CHECK(adc_oneshot_config_channel(adc, LIGHT_ADC_CHAN, &chan_cfg));

    vTaskDelay(pdMS_TO_TICKS(2000)); /* the DHT22 needs time after power-on */

    run_replay();
    run_ab_timing();
    run_controller_c();

    printf("LIVE MODE START (Controller B drives the LEDs)\n");
    for (;;) {
        record_t r = {0};

        /* A failed read leaves both T and H missing (policy.md, Part 2). */
        int t10 = 0, h10 = 0;
        if (dht22_read(&t10, &h10) == 0) {
            r.has_t = true;
            r.t10 = (int16_t)t10;
            r.has_h = true;
            r.h10 = (int16_t)h10;
        }

        /* The module reads low in bright light. */
        int raw = 0;
        ESP_ERROR_CHECK(adc_oneshot_read(adc, LIGHT_ADC_CHAN, &raw));
        r.has_l = true;
        r.l10 = (int16_t)(((4095 - raw) * 1000 + 2047) / 4095);

        r.has_occ = true;
        r.occ = gpio_get_level(PIN_PIR) != 0;

        command_t b = controller_b(&r);
        command_t a = controller_a(&r);
        drive_outputs(b);

        print_record(&r);
        printf("| B fan=%s light=%s alarm=%s | A fan=%s light=%s alarm=%s\n",
               on_off(b.fan), on_off(b.light), on_off(b.alarm),
               on_off(a.fan), on_off(a.light), on_off(a.alarm));

        vTaskDelay(pdMS_TO_TICKS(2000));
    }
}

void app_main(void)
{
    /* Wi-Fi and HTTP need more stack than the default main task has. */
    xTaskCreate(experiment_task, "experiment", 8192, NULL, 5, NULL);
}
