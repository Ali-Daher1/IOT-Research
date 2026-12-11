/* Pin plan for the Adafruit HUZZAH32 (must match the wiring guide). */
#pragma once
#include "driver/gpio.h"

#include "controllers.h"

#define PIN_DHT        GPIO_NUM_4   /* A5: DHT22 data          */
#define PIN_PIR        GPIO_NUM_27  /* 27: PIR signal          */
#define PIN_LED_FAN    GPIO_NUM_25  /* A1: green LED  (fan)    */
#define PIN_LED_LIGHT  GPIO_NUM_26  /* A0: yellow LED (light)  */
#define PIN_LED_ALARM  GPIO_NUM_21  /* 21: red LED    (alarm)  */
#define LIGHT_ADC_CHAN ADC_CHANNEL_6 /* A2 / GPIO34: light module AO */

/* Write the three outputs. The alarm is written last on purpose: the end of
 * a timed run is when this function returns (policy.md, Part 4, Timing). */
static inline void drive_outputs(command_t c)
{
    gpio_set_level(PIN_LED_FAN, c.fan);
    gpio_set_level(PIN_LED_LIGHT, c.light);
    gpio_set_level(PIN_LED_ALARM, c.alarm);
}
