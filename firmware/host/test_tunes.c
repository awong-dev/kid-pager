/* Host test for tunes.c: the Mario table expands to the right onsets in ms. */
#include <stdio.h>

#include "tunes.h"

static int fails;
#define CHECK(c)                                                                              \
    do {                                                                                      \
        if (!(c)) {                                                                           \
            printf("FAIL line %d: %s\n", __LINE__, #c);                                       \
            fails++;                                                                          \
        }                                                                                     \
    } while (0)

/* Expected onsets in ms for all notes (units * TUNE_MARIO_UNIT_MS). */
static const uint32_t k_onset[TUNE_MARIO_NOTES] = {
    0, 270, 360, 630, 900, 990, 1350, 1620, 1710, 1980,
    2340, 2430, 2790, 3060, 3150, 3420, 3690, 3780, 4050, 5580,
    5850, 5940, 6210, 6480, 6570, 6930, 7200, 7290, 7560, 7920,
    8010, 8370, 8640, 8730, 9000, 9270, 9360, 9630,
};
static const uint16_t k_hz[TUNE_MARIO_NOTES] = {
    370, 311, 370, 415, 311, 415, 466, 311, 466, 415,
    392, 415, 370, 311, 370, 415, 311, 415, 466, 494,
    415, 494, 554, 415, 554, 622, 415, 622, 554, 523,
    554, 494, 415, 494, 554, 415, 554, 622,
};

static void check_expand(size_t n)
{
    buzzer_note_t seq[TUNE_MARIO_MAX_STEPS];
    size_t steps = tune_mario_expand(n, seq, TUNE_MARIO_MAX_STEPS);
    CHECK(steps == 2 * n - 1);
    uint32_t t = 0;
    size_t note = 0;
    for (size_t i = 0; i < steps; i++) {
        if (i % 2 == 0) {
            CHECK(seq[i].hz == k_hz[note]);
            CHECK(seq[i].ms == TUNE_MARIO_ON_MS);
            CHECK(t == k_onset[note]);
            note++;
        } else {
            CHECK(seq[i].hz == 0);
            CHECK(seq[i].ms > 0 || k_onset[note] - k_onset[note - 1] == TUNE_MARIO_ON_MS);
        }
        t += seq[i].ms;
    }
    CHECK(note == n);
    CHECK(t == k_onset[n - 1] + TUNE_MARIO_ON_MS);
}

int main(void)
{
    CHECK(TUNE_MARIO_DEFAULT_NOTES == 22);
    for (size_t i = 0; i < TUNE_MARIO_NOTES; i++) {
        CHECK(tune_mario_onset_ms(i) == k_onset[i]);
        CHECK(tune_mario_hz(i) == k_hz[i]);
    }
    CHECK(tune_mario_onset_ms(TUNE_MARIO_NOTES) == 0 && tune_mario_hz(TUNE_MARIO_NOTES) == 0);
    check_expand(TUNE_MARIO_DEFAULT_NOTES);
    check_expand(TUNE_MARIO_NOTES);
    check_expand(1);

    buzzer_note_t small[4];
    CHECK(tune_mario_expand(22, small, 4) == 0);
    CHECK(tune_mario_expand(0, small, 4) == 0);
    /* clamp above the table */
    buzzer_note_t big[TUNE_MARIO_MAX_STEPS];
    CHECK(tune_mario_expand(500, big, TUNE_MARIO_MAX_STEPS) == 2 * TUNE_MARIO_NOTES - 1);
    /* 3 units between notes 0 and 1: rest 270 - 86 */
    CHECK(big[1].hz == 0 && big[1].ms == 184);
    /* 1 unit between notes 1 and 2: a 4 ms rest */
    CHECK(big[3].hz == 0 && big[3].ms == 4);

    if (fails == 0) {
        printf("test_tunes: all passed\n");
        return 0;
    }
    printf("test_tunes: %d failures\n", fails);
    return 1;
}
