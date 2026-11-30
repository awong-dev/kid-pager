
#include "board.h"

#include "driver/gpio.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "nvs.h"

#include "accel.h"
#include "pins.h"

static const char *TAG = "board";

#define BOARD_NVS_NS "board"
#define BOARD_WHO_BREADBOARD 0x33
#define BOARD_WHO_CARRIER 0x11

static board_kind_t s_kind = BOARD_BREADBOARD;
static board_src_t s_src = BOARD_SRC_DEFAULT;
static uint8_t s_who = 0;
static bool s_who_ok = false;

static uint8_t board_nvs_get(const char *key)
{
    nvs_handle_t h;
    uint8_t v = 0;
    if (nvs_open(BOARD_NVS_NS, NVS_READONLY, &h) == ESP_OK) {
        if (nvs_get_u8(h, key, &v) != ESP_OK) {
            v = 0;
        }
        nvs_close(h);
    }
    return v;
}

static bool board_nvs_put(const char *key, uint8_t v)
{
    nvs_handle_t h;
    if (nvs_open(BOARD_NVS_NS, NVS_READWRITE, &h) != ESP_OK) {
        return false;
    }
    bool ok = nvs_set_u8(h, key, v) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

static bool board_kind_valid(uint8_t k)
{
    return k == BOARD_BREADBOARD || k == BOARD_CARRIER_V02 || k == BOARD_CARRIER_MINIMAL;
}

// Both carriers answer WHO_AM_I 0x11; IO44 (UART0 RX) tells them apart: v0.2 has a 10k pull-up to
// 3V3 there, carrier-minimal leaves the pad open. Only the pulls are touched, so a UART0 console
// keeps its pin function. Sampled for 2 ms because an incoming byte holds the line low for at most
// ~80 us. Power effect: ~2 ms busy wait at boot.
static board_kind_t board_probe_carrier(void)
{
    const gpio_num_t rx = (gpio_num_t) PAGER_PIN_UART0_RX;
    gpio_set_direction(rx, GPIO_MODE_INPUT);
    gpio_set_pull_mode(rx, GPIO_PULLDOWN_ONLY);
    esp_rom_delay_us(200);
    bool high = false;
    for (int i = 0; i < 40 && !high; i++) {
        high = gpio_get_level(rx) == 1;
        esp_rom_delay_us(50);
    }
    gpio_set_pull_mode(rx, GPIO_PULLUP_ONLY);
    return high ? BOARD_CARRIER_V02 : BOARD_CARRIER_MINIMAL;
}

// Power effect: one I2C read, at most one NVS write.
void board_init(void)
{
    uint8_t kind = board_nvs_get("kind");
    uint8_t last = board_nvs_get("last");
    s_who_ok = accel_probe_id(&s_who);

    if (board_kind_valid(kind)) {
        s_kind = (board_kind_t) kind;
        s_src = BOARD_SRC_FIXED;
    } else if (s_who_ok && (s_who == BOARD_WHO_BREADBOARD || s_who == BOARD_WHO_CARRIER)) {
        s_kind = s_who == BOARD_WHO_CARRIER ? board_probe_carrier() : BOARD_BREADBOARD;
        s_src = BOARD_SRC_AUTO;
        if (last != (uint8_t) s_kind) {
            board_nvs_put("last", (uint8_t) s_kind);
        }
    } else if (board_kind_valid(last)) {
        s_kind = (board_kind_t) last;
        s_src = BOARD_SRC_LAST;
    } else {
#if !CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG
        s_kind = BOARD_CARRIER_V02; // carrier build (UART0 console)
        s_src = BOARD_SRC_DEFAULT;
        ESP_LOGW(TAG, "accelerometer WHO_AM_I unreadable and no history: assuming carrier-v0.2 (carrier build)");
#else
        s_kind = BOARD_BREADBOARD;
        s_src = BOARD_SRC_DEFAULT;
        ESP_LOGW(TAG, "accelerometer WHO_AM_I unreadable and no history: assuming breadboard");
#endif
    }
    ESP_LOGI(TAG, "board %s (%s), WHO_AM_I %s0x%02x", board_name(), board_source_name(),
             s_who_ok ? "" : "(read failed) ", (unsigned) s_who);
}

board_kind_t board_get(void) { return s_kind; }
const char *board_name(void)
{
    switch (s_kind) {
    case BOARD_CARRIER_V02: return "carrier-v0.2";
    case BOARD_CARRIER_MINIMAL: return "carrier-minimal";
    default: return "breadboard";
    }
}
board_src_t board_source(void) { return s_src; }

const char *board_source_name(void)
{
    switch (s_src) {
    case BOARD_SRC_FIXED: return "fixed";
    case BOARD_SRC_AUTO: return "auto";
    case BOARD_SRC_LAST: return "last";
    default: return "default";
    }
}

bool board_is_carrier(void) { return s_kind == BOARD_CARRIER_V02 || s_kind == BOARD_CARRIER_MINIMAL; }

bool board_who_am_i(uint8_t *who)
{
    if (s_who_ok) {
        *who = s_who;
    }
    return s_who_ok;
}

int board_disp_vcc_en_pin(void) { return board_is_carrier() ? -1 : PAGER_PIN_DISP_VCC_EN; }
int board_disp_srcs_pin(void) { return board_is_carrier() ? -1 : PAGER_PIN_DISP_SRCS; }
int board_disp_miso_pin(void) { return board_is_carrier() ? -1 : PAGER_PIN_DISP_MISO; }

bool board_has_haptic(void) { return board_is_carrier(); }
bool board_has_piezo(void) { return board_is_carrier(); }
bool board_has_frontlight(void) { return board_is_carrier(); }
bool board_has_ext_led(void) { return board_is_carrier(); }
bool board_has_fuel_gauge(void) { return board_is_carrier(); }

board_kind_t board_stored_kind(void) { return (board_kind_t) board_nvs_get("kind"); }

// Power effect: one NVS write; applies after reboot.
bool board_set_kind(board_kind_t k) { return board_nvs_put("kind", (uint8_t) k); }

int board_usb_det_active_level(void) { return s_kind == BOARD_CARRIER_MINIMAL ? 0 : 1; }

bool board_usb_present(void)
{
    return gpio_get_level((gpio_num_t) PAGER_PIN_USB_DET) == board_usb_det_active_level();
}

void board_read_charger_pins(int *usb_det, int *stat1, int *stat2)
{
    const gpio_num_t p[3] = { (gpio_num_t) PAGER_PIN_USB_DET, (gpio_num_t) PAGER_PIN_CHG_STAT1,
                              (gpio_num_t) PAGER_PIN_CHG_STAT2 };
    int v[3];
    for (int i = 0; i < 3; i++) {
        gpio_set_direction(p[i], GPIO_MODE_INPUT);
        v[i] = gpio_get_level(p[i]);
    }
    *usb_det = v[0];
    *stat1 = v[1];
    *stat2 = v[2];
}
