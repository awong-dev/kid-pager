#include "cmd.h"

#include <string.h>

#include "cbor.h"

/* PROTOCOL.md §10 keys; `cmd` members: ring=0; `ring` members: s=0. */
#define CMDK_ID 1
#define CMDK_TS 2
#define CMDK_KIND 6
#define CMDK_CMD 82
#define CMD_KEY_RING 0
#define RING_KEY_S 0

static bool parse_ring(cbor_r_t *r, cmd_parsed_t *out)
{
    out->have_ring = true;
    out->ring_ok = false;
    uint32_t count;
    if (!cbor_r_map(r, &count)) {
        return cbor_r_skip(r);
    }
    for (uint32_t i = 0; i < count; i++) {
        uint32_t key;
        if (!cbor_r_key(r, &key)) {
            return false;
        }
        uint64_t s;
        if (key == RING_KEY_S && cbor_r_uint(r, &s)) {
            out->ring_s = s > CMD_RING_MAX_S ? (uint8_t) CMD_RING_MAX_S : (uint8_t) s;
            out->ring_ok = true;
        } else if (!cbor_r_skip(r)) {
            return false;
        }
    }
    return true;
}

static bool parse_cmd_map(cbor_r_t *r, cmd_parsed_t *out)
{
    uint32_t count;
    if (!cbor_r_map(r, &count)) {
        return cbor_r_skip(r); /* not a map: no member applies */
    }
    for (uint32_t i = 0; i < count; i++) {
        uint32_t key;
        if (!cbor_r_key(r, &key)) {
            return false;
        }
        if (key == CMD_KEY_RING) {
            if (!parse_ring(r, out)) {
                return false;
            }
        } else if (!cbor_r_skip(r)) {
            return false;
        }
    }
    return true;
}

cmd_parse_t cmd_parse(const uint8_t *buf, uint16_t len, bool sig_pair_present, cmd_parsed_t *out)
{
    memset(out, 0, sizeof(*out));

    cbor_r_t r;
    cbor_r_init(&r, buf, len);
    uint32_t count;
    if (!cbor_r_map(&r, &count) || count == 0) {
        return CMD_PARSE_NOT_CMD;
    }
    if (sig_pair_present) {
        /* auth_verify() trims `sig` without rewriting the pair count (PROTOCOL.md §14.3) */
        count -= 1;
    }

    bool is_cmd = false;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t key;
        bool ok = cbor_r_key(&r, &key);
        if (ok) {
            switch (key) {
            case CMDK_ID: {
                const char *s;
                size_t slen;
                ok = cbor_r_tstr(&r, &s, &slen);
                if (ok && slen < sizeof(out->id)) {
                    memcpy(out->id, s, slen);
                    out->id[slen] = '\0';
                }
                break;
            }
            case CMDK_TS: {
                uint64_t ts;
                if (cbor_r_uint(&r, &ts)) {
                    out->have_ts = ts <= (uint64_t) INT64_MAX;
                    out->ts = (int64_t) ts;
                } else {
                    ok = cbor_r_skip(&r);
                }
                break;
            }
            case CMDK_KIND: {
                const char *s;
                size_t slen;
                ok = cbor_r_tstr(&r, &s, &slen);
                if (ok) {
                    is_cmd = (slen == 3 && memcmp(s, "cmd", 3) == 0);
                }
                break;
            }
            case CMDK_CMD:
                ok = parse_cmd_map(&r, out);
                break;
            default:
                ok = cbor_r_skip(&r);
                break;
            }
        }
        if (!ok) {
            return is_cmd ? CMD_PARSE_BAD : CMD_PARSE_NOT_CMD;
        }
    }
    return is_cmd ? CMD_PARSE_OK : CMD_PARSE_NOT_CMD;
}

cmd_act_t cmd_decide(const cmd_parsed_t *p, bool req_sig, bool can_ring, bool have_clock,
                     int64_t now_s, const cmd_rtc_t *last, uint8_t *s_out)
{
    if (!req_sig || !can_ring || !have_clock || !p->have_ts || p->id[0] == '\0') {
        return CMD_ACT_DROP;
    }
    int64_t skew = now_s - p->ts;
    if (skew > CMD_MAX_SKEW_S || skew < -CMD_MAX_SKEW_S) {
        return CMD_ACT_DROP;
    }
    if (!p->have_ring || !p->ring_ok) {
        return CMD_ACT_DROP;
    }
    if (last->id[0] != '\0') {
        if (strncmp(last->id, p->id, CMD_ID_MAX) == 0) {
            return last->silenced ? CMD_ACT_ACK_READ : CMD_ACT_ACK_SHOWN;
        }
        if (p->ts < (int64_t) last->ts) {
            return CMD_ACT_ACK_SHOWN;
        }
    }
    *s_out = p->ring_s;
    return p->ring_s == 0 ? CMD_ACT_RING_STOP : CMD_ACT_RING_START;
}

uint32_t cmd_caps(bool req_sig, bool have_clock, bool can_ring)
{
    return (req_sig && have_clock && can_ring) ? CMD_CAP_RING : 0;
}

#ifdef ESP_PLATFORM

#include "board.h"
#include "buzzer.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "ident.h"
#include "input.h"
#include "msg.h"
#include "net.h"

static const char *TAG = "cmd";

static void rtc_noop(void) {}
static cmd_rtc_t s_rtc_fallback;
static cmd_rtc_t *s_rtc = &s_rtc_fallback;
static cmd_rtc_lock_fn s_rtc_lock = rtc_noop;
static cmd_rtc_unlock_fn s_rtc_unlock = rtc_noop;
static cmd_rtc_save_fn s_rtc_save = rtc_noop;

/* Guards s_on and s_id (modem event task, modes task, esp_timer task); never held across another lock. */
static SemaphoreHandle_t s_mtx;
static StaticSemaphore_t s_mtx_buf;
static esp_timer_handle_t s_timer;
static volatile bool s_on;
static char s_id[CMD_ID_MAX];

void cmd_bind_rtc(cmd_rtc_t *rtc, cmd_rtc_lock_fn lock, cmd_rtc_unlock_fn unlock,
                  cmd_rtc_save_fn save)
{
    s_rtc = rtc;
    s_rtc_lock = lock;
    s_rtc_unlock = unlock;
    s_rtc_save = save;
}

static void ring_timeout(void *arg)
{
    (void) arg;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    bool was_on = s_on;
    s_on = false;
    xSemaphoreGive(s_mtx);
    if (was_on) {
        buzzer_stop();
        ESP_LOGI(TAG, "ring: time up");
    }
}

void cmd_init(void)
{
    if (s_mtx) {
        return;
    }
    s_mtx = xSemaphoreCreateMutexStatic(&s_mtx_buf);
    const esp_timer_create_args_t ta = {.callback = ring_timeout, .name = "ring"};
    ESP_ERROR_CHECK(esp_timer_create(&ta, &s_timer));
}

bool cmd_ring_active(void) { return s_on; }

bool cmd_ring_start(uint32_t seconds, const char *id)
{
    if (!board_has_piezo() || s_mtx == NULL) {
        return false;
    }
    if (seconds > CMD_RING_MAX_S) {
        seconds = CMD_RING_MAX_S;
    }
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    strncpy(s_id, id ? id : "", sizeof(s_id) - 1);
    s_id[sizeof(s_id) - 1] = '\0';
    s_on = true;
    xSemaphoreGive(s_mtx);
    esp_timer_stop(s_timer); /* ESP_ERR_INVALID_STATE when idle is fine */
    esp_timer_start_once(s_timer, (uint64_t) seconds * 1000000ULL);
    buzzer_stop();
    buzzer_play_mario_loop();
    input_arm_awake(); /* the render brings the CardKB rail up and keeps the loop awake */
    ESP_LOGI(TAG, "ring: start %us", (unsigned) seconds);
    return true;
}

void cmd_ring_stop(void)
{
    if (s_mtx == NULL) {
        return;
    }
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    bool was_on = s_on;
    s_on = false;
    xSemaphoreGive(s_mtx);
    esp_timer_stop(s_timer);
    if (was_on) {
        buzzer_stop();
        ESP_LOGI(TAG, "ring: stopped");
    }
}

bool cmd_ring_silence(void)
{
    if (s_mtx == NULL) {
        return false;
    }
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    bool was_on = s_on;
    char id[CMD_ID_MAX];
    memcpy(id, s_id, sizeof(id));
    s_on = false;
    xSemaphoreGive(s_mtx);
    if (!was_on) {
        return false;
    }
    esp_timer_stop(s_timer);
    buzzer_stop();
    if (id[0] != '\0') {
        s_rtc_lock();
        if (strncmp(s_rtc->id, id, CMD_ID_MAX) == 0) {
            s_rtc->silenced = 1;
            s_rtc_save();
        }
        s_rtc_unlock();
        msg_mark_read(id);
    }
    ESP_LOGI(TAG, "ring: silenced by a key");
    return true;
}

static void ack(const char *id, bool read)
{
    if (read) {
        msg_mark_read(id);
    } else {
        msg_mark_shown(id);
    }
}

bool cmd_ingest_cbor(const uint8_t *buf, uint16_t len)
{
    const bool req_sig = (ident_get_flags() & IDENT_FLAG_REQ_SIG) != 0;
    cmd_parsed_t p;
    cmd_parse_t pr = cmd_parse(buf, len, req_sig, &p);
    if (pr == CMD_PARSE_NOT_CMD) {
        return false;
    }

    int64_t now_s = 0;
    const bool have_clock = net_get_clock(&now_s);
    cmd_rtc_t last;
    s_rtc_lock();
    last = *s_rtc;
    s_rtc_unlock();

    uint8_t s = 0;
    cmd_act_t act = (pr == CMD_PARSE_OK)
                        ? cmd_decide(&p, req_sig, board_has_piezo(), have_clock, now_s, &last, &s)
                        : CMD_ACT_DROP;

    switch (act) {
    case CMD_ACT_DROP:
        msg_count_malformed();
        ESP_LOGI(TAG, "cmd dropped (not acked)");
        break;
    case CMD_ACT_ACK_SHOWN:
    case CMD_ACT_ACK_READ:
        ack(p.id, act == CMD_ACT_ACK_READ);
        break;
    case CMD_ACT_RING_START:
    case CMD_ACT_RING_STOP:
        s_rtc_lock();
        memset(s_rtc, 0, sizeof(*s_rtc));
        memcpy(s_rtc->id, p.id, sizeof(s_rtc->id));
        s_rtc->ts = (uint32_t) p.ts;
        s_rtc_save();
        s_rtc_unlock();
        if (act == CMD_ACT_RING_START) {
            cmd_ring_start(s, p.id);
        } else {
            cmd_ring_stop();
        }
        ack(p.id, false);
        break;
    }
    return true;
}

#endif
