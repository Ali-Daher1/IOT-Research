idf_component_register(SRCS "main.c" "controllers.c" "controller_c.c"
                    INCLUDE_DIRS "."
                    PRIV_REQUIRES esp_driver_gpio esp_adc esp_timer
                                  esp_wifi esp_event esp_netif nvs_flash
                                  esp_http_client)
