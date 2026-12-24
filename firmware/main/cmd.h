/* `kind:"cmd"` one-shot device orders; today only `cmd.ring`, the "find my pager" tune
 * (docs/PROTOCOL.md §3.2, §10). */
#ifndef CMD_H
#define CMD_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define CMD_ID_MAX 17          /* 16 chars + NUL, PROTOCOL.md §1 */
#define CMD_RING_MAX_S 120u    /* longest ring; a larger `s` clamps to it */
#define CMD_MAX_SKEW_S 300     /* a command applies only within this of its `ts` */
#define CMD_CAP_RING 0x1u      /* /status `cmdc` bit 0 */

/* Last applied ring order (RTC memory, PROTOCOL.md §9.3); an all-zero record is "none". */
typedef struct {
    char id[CMD_ID_MAX];
    uint8_t silenced; /* a key silenced the start */
    uint8_t _pad[2];
    uint32_t ts;
} cmd_rtc_t;

typedef enum {
    CMD_PARSE_NOT_CMD = 0, /* not `kind:"cmd"`: the caller falls through */
    CMD_PARSE_BAD,         /* `kind:"cmd"` but undecodable */
    CMD_PARSE_OK,
} cmd_parse_t;

typedef struct {
    char id[CMD_ID_MAX]; /* empty if absent or too long */
    bool have_ts;
    int64_t ts;
    bool have_ring;      /* `cmd.ring` present */
    bool ring_ok;        /* ... with a uint `s` */
    uint8_t ring_s;      /* 0..CMD_RING_MAX_S, clamped */
} cmd_parsed_t;

/* Decodes a verified /down envelope (`sig_pair_present`: trailing sig pair already trimmed). Unknown
 * keys and unknown `cmd` members are skipped. */
cmd_parse_t cmd_parse(const uint8_t *buf, uint16_t len, bool sig_pair_present, cmd_parsed_t *out);

typedef enum {
    CMD_ACT_DROP = 0,   /* count it, no ack */
    CMD_ACT_ACK_SHOWN,  /* ack `shown`, change nothing */
    CMD_ACT_ACK_READ,   /* ack `read`, change nothing */
    CMD_ACT_RING_START, /* start (or restart) the ring for *s_out seconds */
    CMD_ACT_RING_STOP,
} cmd_act_t;

/* What to do with a parsed order. `can_ring` is false on a board without a piezo. */
cmd_act_t cmd_decide(const cmd_parsed_t *p, bool req_sig, bool can_ring, bool have_clock,
                     int64_t now_s, const cmd_rtc_t *last, uint8_t *s_out);

/* /status `cmdc` bits to advertise: 0 unless the pager signs, its clock is known and it has a piezo. */
uint32_t cmd_caps(bool req_sig, bool have_clock, bool can_ring);

#ifdef ESP_PLATFORM

typedef void (*cmd_rtc_lock_fn)(void);
typedef void (*cmd_rtc_unlock_fn)(void);
typedef void (*cmd_rtc_save_fn)(void); /* called with the lock held */

void cmd_bind_rtc(cmd_rtc_t *rtc, cmd_rtc_lock_fn lock, cmd_rtc_unlock_fn unlock,
                  cmd_rtc_save_fn save);

/* Creates the ring timer; after buzzer_init(). Power effect: none. */
void cmd_init(void);

/* `cmd` intercept: true if consumed (the caller must not pass it to later handlers). Modem event
 * task. Power effect: a ring start holds the modes loop out of light sleep until it ends. */
bool cmd_ingest_cbor(const uint8_t *buf, uint16_t len);

/* Ring state, readable from any task. While true the loop must not light-sleep (esp_timer and the
 * piezo stop in it). */
bool cmd_ring_active(void);

/* Starts the looping tune for `seconds` (clamped to CMD_RING_MAX_S) and opens the UI-awake window so the
 * keyboard rail is on; `id` is the order a silencing key acks. False without a piezo. Power effect:
 * piezo drive plus CPU wakes per note, no light sleep for `seconds`. */
bool cmd_ring_start(uint32_t seconds, const char *id);

/* Stops the tune; no ack. Power effect: piezo off, light sleep allowed again. */
void cmd_ring_stop(void);

/* A key or button press while ringing: stops the tune and acks the start order `read`. False if not
 * ringing. Modes task. Power effect: piezo off, one queued ack. */
bool cmd_ring_silence(void);

#endif /* ESP_PLATFORM */

#ifdef __cplusplus
}
#endif

#endif /* CMD_H */
