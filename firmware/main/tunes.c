/* Built-in tune table: lead line at 167 bpm, onsets in 1/4-beat units of 90 ms. */
#include "tunes.h"

typedef struct {
    uint16_t hz;
    uint16_t unit; /* onset, in TUNE_MARIO_UNIT_MS units */
} mario_note_t;

static const mario_note_t k_mario[TUNE_MARIO_NOTES] = {
    {NOTE_FS4, 0},   {NOTE_DS4, 3},   {NOTE_FS4, 4},   {NOTE_GS4, 7},   {NOTE_DS4, 10},
    {NOTE_GS4, 11},  {NOTE_AS4, 15},  {NOTE_DS4, 18},  {NOTE_AS4, 19},  {NOTE_GS4, 22},
    {NOTE_G4, 26},   {NOTE_GS4, 27},  {NOTE_FS4, 31},  {NOTE_DS4, 34},  {NOTE_FS4, 35},
    {NOTE_GS4, 38},  {NOTE_DS4, 41},  {NOTE_GS4, 42},  {NOTE_AS4, 45},
    {NOTE_B4, 62},   {NOTE_GS4, 65},  {NOTE_B4, 66},   {NOTE_CS5, 69},  {NOTE_GS4, 72},
    {NOTE_CS5, 73},  {NOTE_DS5, 77},  {NOTE_GS4, 80},  {NOTE_DS5, 81},  {NOTE_CS5, 84},
    {NOTE_C5, 88},   {NOTE_CS5, 89},  {NOTE_B4, 93},   {NOTE_GS4, 96},  {NOTE_B4, 97},
    {NOTE_CS5, 100}, {NOTE_GS4, 103}, {NOTE_CS5, 104}, {NOTE_DS5, 107},
};

uint32_t tune_mario_onset_ms(size_t i)
{
    return i < TUNE_MARIO_NOTES ? (uint32_t) k_mario[i].unit * TUNE_MARIO_UNIT_MS : 0;
}

uint16_t tune_mario_hz(size_t i)
{
    return i < TUNE_MARIO_NOTES ? k_mario[i].hz : 0;
}

size_t tune_mario_expand(size_t n, buzzer_note_t *out, size_t cap)
{
    if (n > TUNE_MARIO_NOTES) {
        n = TUNE_MARIO_NOTES;
    }
    if (out == NULL || n == 0) {
        return 0;
    }
    size_t need = 2 * n - 1;
    if (cap < need) {
        return 0;
    }
    size_t w = 0;
    for (size_t i = 0; i < n; i++) {
        out[w++] = (buzzer_note_t) {.hz = k_mario[i].hz, .ms = TUNE_MARIO_ON_MS};
        if (i + 1 < n) {
            uint32_t gap = tune_mario_onset_ms(i + 1) - tune_mario_onset_ms(i) - TUNE_MARIO_ON_MS;
            out[w++] = (buzzer_note_t) {.hz = 0, .ms = (uint16_t) gap};
        }
    }
    return w;
}
