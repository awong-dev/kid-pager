/* Host tests for cmd.c: `kind:"cmd"` parsing and the apply/drop/re-ack decision.
 * Keys are PROTOCOL.md §10: 1=id 2=ts 6=kind 82=cmd; cmd.ring=0; ring.s=0. */
#include "cmd.h"

#include <stdio.h>
#include <string.h>

#include "cbor.h"

static int g_failures = 0;

#define CHECK(cond, ...)                                \
    do {                                                 \
        if (!(cond)) {                                   \
            printf("FAIL %s:%d: ", __FILE__, __LINE__);  \
            printf(__VA_ARGS__);                         \
            printf("\n");                                \
            g_failures++;                                \
        }                                                \
    } while (0)

#define NOW 2000000000LL

/* Builds {id, ts, kind:"cmd", cmd:{ring:{s}}}; `s_kind` picks how `s` is encoded. */
typedef enum { S_UINT, S_NINT, S_TSTR, S_NONE } s_kind_t;

static size_t build(uint8_t *buf, size_t cap, const char *id, int64_t ts, s_kind_t sk, int64_t s,
                    bool with_ring, bool unknown_member)
{
    cbor_w_t w;
    cbor_w_init(&w, buf, cap);
    cbor_w_map(&w, 4);
    cbor_w_tstr(&w, 1, id, strlen(id));
    cbor_w_uint(&w, 2, (uint64_t) ts);
    cbor_w_tstr(&w, 6, "cmd", 3);
    cbor_w_map_key(&w, 82, (with_ring ? 1 : 0) + (unknown_member ? 1 : 0));
    if (unknown_member) {
        cbor_w_uint(&w, 9, 7);
    }
    if (with_ring) {
        cbor_w_map_key(&w, 0, sk == S_NONE ? 0 : 1);
        switch (sk) {
        case S_UINT:
            cbor_w_uint(&w, 0, (uint64_t) s);
            break;
        case S_NINT:
            cbor_w_nint(&w, 0, s);
            break;
        case S_TSTR:
            cbor_w_tstr(&w, 0, "60", 2);
            break;
        case S_NONE:
            break;
        }
    }
    CHECK(!w.err, "fixture overflow");
    return w.len;
}

static cmd_act_t run(const uint8_t *buf, size_t len, const cmd_rtc_t *last, uint8_t *s)
{
    cmd_parsed_t p;
    cmd_parse_t r = cmd_parse(buf, (uint16_t) len, false, &p);
    if (r != CMD_PARSE_OK) {
        return CMD_ACT_DROP;
    }
    return cmd_decide(&p, true, true, true, NOW, last, s);
}

static void test_parse(void)
{
    uint8_t buf[96];
    cmd_parsed_t p;
    size_t n = build(buf, sizeof(buf), "m_7f3a91c0", NOW, S_UINT, 90, true, false);
    CHECK(cmd_parse(buf, (uint16_t) n, false, &p) == CMD_PARSE_OK, "well-formed ring parses");
    CHECK(strcmp(p.id, "m_7f3a91c0") == 0 && p.have_ts && p.ts == NOW, "id/ts");
    CHECK(p.have_ring && p.ring_ok && p.ring_s == 90, "s=90");

    n = build(buf, sizeof(buf), "m_7f3a91c0", NOW, S_UINT, 5000, true, false);
    cmd_parse(buf, (uint16_t) n, false, &p);
    CHECK(p.ring_ok && p.ring_s == CMD_RING_MAX_S, "s above 120 clamps to 120, got %u", p.ring_s);

    n = build(buf, sizeof(buf), "m_7f3a91c0", NOW, S_UINT, 0, true, false);
    cmd_parse(buf, (uint16_t) n, false, &p);
    CHECK(p.ring_ok && p.ring_s == 0, "s=0 parses as stop");

    n = build(buf, sizeof(buf), "m_7f3a91c0", NOW, S_NINT, -1, true, false);
    cmd_parse(buf, (uint16_t) n, false, &p);
    CHECK(p.have_ring && !p.ring_ok, "negative s is malformed");
    n = build(buf, sizeof(buf), "m_7f3a91c0", NOW, S_TSTR, 0, true, false);
    cmd_parse(buf, (uint16_t) n, false, &p);
    CHECK(p.have_ring && !p.ring_ok, "text s is malformed");
    n = build(buf, sizeof(buf), "m_7f3a91c0", NOW, S_NONE, 0, true, false);
    cmd_parse(buf, (uint16_t) n, false, &p);
    CHECK(p.have_ring && !p.ring_ok, "missing s is malformed");

    n = build(buf, sizeof(buf), "m_7f3a91c0", NOW, S_UINT, 30, false, true);
    CHECK(cmd_parse(buf, (uint16_t) n, false, &p) == CMD_PARSE_OK && !p.have_ring,
          "unknown member only: parsed, no ring");
    n = build(buf, sizeof(buf), "m_7f3a91c0", NOW, S_UINT, 30, true, true);
    cmd_parse(buf, (uint16_t) n, false, &p);
    CHECK(p.have_ring && p.ring_ok && p.ring_s == 30, "unknown member beside ring is skipped");

    /* a sig pair the verifier trimmed is not read as a field */
    n = build(buf, sizeof(buf), "m_7f3a91c0", NOW, S_UINT, 30, true, false);
    buf[0] = 0xa5; /* header says 5 pairs, only 4 follow */
    CHECK(cmd_parse(buf, (uint16_t) n, true, &p) == CMD_PARSE_OK, "trimmed sig pair is not read");

    /* not a cmd */
    cbor_w_t w;
    cbor_w_init(&w, buf, sizeof(buf));
    cbor_w_map(&w, 2);
    cbor_w_tstr(&w, 1, "m_1", 3);
    cbor_w_tstr(&w, 6, "cfg", 3);
    CHECK(cmd_parse(buf, (uint16_t) w.len, false, &p) == CMD_PARSE_NOT_CMD, "cfg is not a cmd");
    cbor_w_init(&w, buf, sizeof(buf));
    cbor_w_map(&w, 1);
    cbor_w_tstr(&w, 1, "m_1", 3);
    CHECK(cmd_parse(buf, (uint16_t) w.len, false, &p) == CMD_PARSE_NOT_CMD, "no kind is not a cmd");

    /* kind cmd, then the map breaks */
    n = build(buf, sizeof(buf), "m_7f3a91c0", NOW, S_UINT, 30, true, false);
    CHECK(cmd_parse(buf, (uint16_t) (n - 3), false, &p) == CMD_PARSE_BAD, "truncated cmd is BAD");
}

static void test_decide(void)
{
    uint8_t buf[96];
    uint8_t s = 99;
    cmd_rtc_t none;
    memset(&none, 0, sizeof(none));

    size_t n = build(buf, sizeof(buf), "m_aaaaaaaa", NOW, S_UINT, 45, true, false);
    CHECK(run(buf, n, &none, &s) == CMD_ACT_RING_START && s == 45, "fresh start");

    n = build(buf, sizeof(buf), "m_aaaaaaaa", NOW, S_UINT, 0, true, false);
    CHECK(run(buf, n, &none, &s) == CMD_ACT_RING_STOP && s == 0, "s=0 stops");

    n = build(buf, sizeof(buf), "m_aaaaaaaa", NOW - 300, S_UINT, 45, true, false);
    CHECK(run(buf, n, &none, &s) == CMD_ACT_RING_START, "exactly 300 s old is fresh");
    n = build(buf, sizeof(buf), "m_aaaaaaaa", NOW - 301, S_UINT, 45, true, false);
    CHECK(run(buf, n, &none, &s) == CMD_ACT_DROP, "301 s old is dropped");
    n = build(buf, sizeof(buf), "m_aaaaaaaa", NOW + 301, S_UINT, 45, true, false);
    CHECK(run(buf, n, &none, &s) == CMD_ACT_DROP, "301 s in the future is dropped");

    n = build(buf, sizeof(buf), "m_aaaaaaaa", NOW, S_NINT, -3, true, false);
    CHECK(run(buf, n, &none, &s) == CMD_ACT_DROP, "malformed s is dropped");
    n = build(buf, sizeof(buf), "m_aaaaaaaa", NOW, S_UINT, 3, false, true);
    CHECK(run(buf, n, &none, &s) == CMD_ACT_DROP, "no applicable member is dropped");

    cmd_parsed_t p;
    n = build(buf, sizeof(buf), "m_aaaaaaaa", NOW, S_UINT, 45, true, false);
    cmd_parse(buf, (uint16_t) n, false, &p);
    CHECK(cmd_decide(&p, false, true, true, NOW, &none, &s) == CMD_ACT_DROP, "unsigned device drops");
    CHECK(cmd_decide(&p, true, true, false, 0, &none, &s) == CMD_ACT_DROP, "no clock drops");
    CHECK(cmd_decide(&p, true, false, true, NOW, &none, &s) == CMD_ACT_DROP, "no piezo drops");

    cmd_rtc_t last;
    memset(&last, 0, sizeof(last));
    strcpy(last.id, "m_aaaaaaaa");
    last.ts = (uint32_t) NOW;
    CHECK(cmd_decide(&p, true, true, true, NOW, &last, &s) == CMD_ACT_ACK_SHOWN, "same id, not silenced");
    last.silenced = 1;
    CHECK(cmd_decide(&p, true, true, true, NOW, &last, &s) == CMD_ACT_ACK_READ, "same id, silenced");

    n = build(buf, sizeof(buf), "m_bbbbbbbb", NOW - 10, S_UINT, 45, true, false);
    cmd_parse(buf, (uint16_t) n, false, &p);
    CHECK(cmd_decide(&p, true, true, true, NOW, &last, &s) == CMD_ACT_ACK_SHOWN,
          "older ts than the stored order: acked shown, nothing applied");
    n = build(buf, sizeof(buf), "m_bbbbbbbb", NOW + 5, S_UINT, 45, true, false);
    cmd_parse(buf, (uint16_t) n, false, &p);
    CHECK(cmd_decide(&p, true, true, true, NOW, &last, &s) == CMD_ACT_RING_START, "newer order applies");
}

static void test_caps(void)
{
    CHECK(cmd_caps(true, true, true) == CMD_CAP_RING, "signs + clock + piezo");
    CHECK(cmd_caps(false, true, true) == 0, "unsigned");
    CHECK(cmd_caps(true, false, true) == 0, "no clock");
    CHECK(cmd_caps(true, true, false) == 0, "no piezo");
    CHECK(sizeof(cmd_rtc_t) == 24, "RTC record is 24 bytes, got %u", (unsigned) sizeof(cmd_rtc_t));
}

int main(void)
{
    test_parse();
    test_decide();
    test_caps();
    if (g_failures) {
        printf("%d failure(s)\n", g_failures);
        return 1;
    }
    printf("test_cmd: all passed\n");
    return 0;
}
