#include "controller_c.h"

#include <stdio.h>
#include <string.h>

#include "esp_event.h"
#include "esp_http_client.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "nvs_flash.h"

#include "board.h"
#include "settings.h"

/* Fallback command (policy.md, Part 4): fan off, light off, alarm on. */
static const command_t FALLBACK = {.fan = false, .light = false, .alarm = true};

#define WIFI_CONNECTED_BIT BIT0
static EventGroupHandle_t s_wifi_events;

static void wifi_event_handler(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(s_wifi_events, WIFI_CONNECTED_BIT);
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *e = (ip_event_got_ip_t *)data;
        printf("Wi-Fi connected. ESP32 address: " IPSTR "\n", IP2STR(&e->ip_info.ip));
        xEventGroupSetBits(s_wifi_events, WIFI_CONNECTED_BIT);
    }
}

bool controller_c_wifi_connect(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);

    s_wifi_events = xEventGroupCreate();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();

    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID,
                                               wifi_event_handler, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP,
                                               wifi_event_handler, NULL));

    wifi_config_t cfg = {0};
    strncpy((char *)cfg.sta.ssid, WIFI_SSID, sizeof(cfg.sta.ssid) - 1);
    strncpy((char *)cfg.sta.password, WIFI_PASSWORD, sizeof(cfg.sta.password) - 1);
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &cfg));
    ESP_ERROR_CHECK(esp_wifi_start());
    /* No power saving, so the radio does not add its own delays. */
    esp_wifi_set_ps(WIFI_PS_NONE);

    printf("Connecting to Wi-Fi \"%s\" ...\n", WIFI_SSID);
    EventBits_t bits = xEventGroupWaitBits(s_wifi_events, WIFI_CONNECTED_BIT, pdFALSE,
                                           pdFALSE, pdMS_TO_TICKS(20000));
    return (bits & WIFI_CONNECTED_BIT) != 0;
}

/* At the deadline D, a timer drives the fallback if no reply has arrived.
 * The attempt then keeps listening until H, only to classify the outcome. */
static esp_timer_handle_t s_deadline_timer;
static volatile bool s_deadline_fired;
static volatile bool s_deadline_done;
static volatile int64_t s_fallback_end_us;

static void deadline_cb(void *arg)
{
    s_deadline_fired = true;
    drive_outputs(FALLBACK);
    s_fallback_end_us = esp_timer_get_time();
    s_deadline_done = true;
}

static int put_tenths(char *buf, size_t size, bool has, int v10)
{
    if (!has) {
        return snprintf(buf, size, "null");
    }
    int a = v10 < 0 ? -v10 : v10;
    return snprintf(buf, size, "%s%d.%d", v10 < 0 ? "-" : "", a / 10, a % 10);
}

/* Record format: policy.md, Part 2. */
static int build_record(char *buf, size_t size, const record_t *r)
{
    char t[12], h[12], l[12];
    put_tenths(t, sizeof(t), r->has_t, r->t10);
    put_tenths(h, sizeof(h), r->has_h, r->h10);
    put_tenths(l, sizeof(l), r->has_l, r->l10);
    return snprintf(buf, size,
                    "{\"temperature_c\": %s, \"humidity_pct\": %s, "
                    "\"light_pct\": %s, \"occupied\": %s}",
                    t, h, l, !r->has_occ ? "null" : (r->occ ? "true" : "false"));
}

static bool parse_output(const char *reply, const char *name, bool *value)
{
    char on[24], off[24];
    snprintf(on, sizeof(on), "\"%s\":\"on\"", name);
    snprintf(off, sizeof(off), "\"%s\":\"off\"", name);
    if (strstr(reply, on)) {
        *value = true;
        return true;
    }
    if (strstr(reply, off)) {
        *value = false;
        return true;
    }
    return false;
}

const char *c_outcome_name(c_outcome_t o)
{
    switch (o) {
    case C_VALID_ON_TIME:     return "valid_on_time";
    case C_INVALID_COMMAND:   return "invalid_command";
    case C_LATE:              return "late";
    default:                  return "transport_failure";
    }
}

void controller_c_attempt(const record_t *r, const char *scenario_id, int attempt,
                          c_attempt_t *out)
{
    /* Start: the record is complete in memory (policy.md, Part 4, Timing). */
    const int64_t start = esp_timer_get_time();

    char body[160];
    char reply[160] = {0};
    char attempt_text[12];
    int body_len = build_record(body, sizeof(body), r);
    snprintf(attempt_text, sizeof(attempt_text), "%d", attempt);

    memset(out, 0, sizeof(*out));
    out->request_bytes = body_len;
    out->reply_bytes = -1;
    out->http_status = -1;
    out->reply_us = -1;

    if (s_deadline_timer == NULL) {
        const esp_timer_create_args_t args = {.callback = deadline_cb, .name = "deadline"};
        ESP_ERROR_CHECK(esp_timer_create(&args, &s_deadline_timer));
    }
    s_deadline_fired = false;
    s_deadline_done = false;
    if (C_DEADLINE_MS > 0) {
        esp_timer_start_once(s_deadline_timer, (uint64_t)C_DEADLINE_MS * 1000);
    }

    bool complete = false;
    esp_http_client_config_t cfg = {
        .url = SERVER_URL,
        .method = HTTP_METHOD_POST,
        .timeout_ms = C_CUTOFF_MS,
    };
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    if (client != NULL) {
        esp_http_client_set_header(client, "Content-Type", "application/json");
        esp_http_client_set_header(client, "X-Scenario-Id", scenario_id);
        esp_http_client_set_header(client, "X-Attempt", attempt_text);
        if (esp_http_client_open(client, body_len) == ESP_OK &&
            esp_http_client_write(client, body, body_len) == body_len &&
            esp_http_client_fetch_headers(client) >= 0) {
            out->http_status = esp_http_client_get_status_code(client);
            int n = esp_http_client_read_response(client, reply, sizeof(reply) - 1);
            if (n >= 0) {
                reply[n] = '\0';
                out->reply_bytes = n;
                complete = true;
            }
        }
        esp_http_client_close(client);
        esp_http_client_cleanup(client);
    }
    const int64_t reply_us = esp_timer_get_time() - start;

    /* Stop the deadline timer. If it already fired, wait until it finished. */
    esp_timer_stop(s_deadline_timer);
    while (s_deadline_fired && !s_deadline_done) {
        vTaskDelay(1);
    }
    const bool deadline_passed =
        s_deadline_fired || (C_DEADLINE_MS > 0 && reply_us > (int64_t)C_DEADLINE_MS * 1000);

    bool laptop_ok = false;    /* the server got a model reply */
    bool schema_valid = false; /* and it passed the reply check */
    command_t model = {0};
    if (complete && out->http_status == 200) {
        if (strstr(reply, "\"status\":\"ok\"") &&
            parse_output(reply, "fan", &model.fan) &&
            parse_output(reply, "light", &model.light) &&
            parse_output(reply, "alarm", &model.alarm)) {
            laptop_ok = true;
            schema_valid = true;
        } else if (strstr(reply, "\"status\":\"invalid\"")) {
            laptop_ok = true;
        }
    }

    /* Outcome, in the order of policy.md, Part 4. */
    if (!laptop_ok || reply_us > (int64_t)C_CUTOFF_MS * 1000) {
        out->outcome = C_TRANSPORT_FAILURE;
    } else {
        out->reply_us = reply_us;
        out->schema_valid = schema_valid;
        out->reply = model;
        if (deadline_passed) {
            out->outcome = C_LATE;
        } else if (!schema_valid) {
            out->outcome = C_INVALID_COMMAND;
        } else {
            out->outcome = C_VALID_ON_TIME;
        }
    }

    /* Drive the outputs. End = the last GPIO write has returned. */
    if (out->outcome == C_VALID_ON_TIME) {
        drive_outputs(model);
        out->driven = model;
        out->latency_us = esp_timer_get_time() - start;
    } else {
        out->fallback = true;
        out->driven = FALLBACK;
        if (s_deadline_fired) {
            out->latency_us = s_fallback_end_us - start; /* driven at D */
        } else {
            drive_outputs(FALLBACK);                      /* driven at once */
            out->latency_us = esp_timer_get_time() - start;
        }
    }
}
