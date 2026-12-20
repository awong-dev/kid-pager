#include "listfilter.h"

#include <stdio.h>
#include <string.h>

static char lower(char c) { return (c >= 'A' && c <= 'Z') ? (char) (c + ('a' - 'A')) : c; }

static bool starts_with(const char *text, const char *query)
{
    while (*query) {
        if (lower(*text) != lower(*query)) {
            return false;
        }
        text++;
        query++;
    }
    return true;
}

listfilter_rank_t listfilter_rank(const char *text, const char *query)
{
    if (query == NULL || query[0] == '\0') {
        return LISTFILTER_PREFIX;
    }
    if (text == NULL) {
        return LISTFILTER_NONE;
    }
    if (starts_with(text, query)) {
        return LISTFILTER_PREFIX;
    }
    for (const char *p = text + (text[0] ? 1 : 0); *p; p++) {
        if (starts_with(p, query)) {
            return LISTFILTER_SUBSTR;
        }
    }
    return LISTFILTER_NONE;
}

void listfilter_clear(listfilter_t *f)
{
    f->q[0] = '\0';
    f->qlen = 0;
}

bool listfilter_active(const listfilter_t *f) { return f->qlen > 0; }

bool listfilter_push(listfilter_t *f, char c)
{
    if (f->qlen + 1 >= LISTFILTER_QUERY_MAX) {
        return false;
    }
    f->q[f->qlen++] = c;
    f->q[f->qlen] = '\0';
    return true;
}

bool listfilter_pop(listfilter_t *f)
{
    if (f->qlen == 0) {
        return false;
    }
    f->q[--f->qlen] = '\0';
    return true;
}

void listfilter_begin(listfilter_t *f)
{
    f->n = 0;
    f->n_prefix = 0;
    f->n_sub = 0;
}

void listfilter_offer(listfilter_t *f, uint8_t index, const char *text, const char *alt)
{
    listfilter_rank_t r = listfilter_rank(text, f->q);
    if (alt != NULL) {
        listfilter_rank_t ra = listfilter_rank(alt, f->q);
        if (ra > r) {
            r = ra;
        }
    }
    if (r == LISTFILTER_PREFIX && f->n_prefix < LISTFILTER_MAX_ROWS) {
        f->idx[f->n_prefix++] = index;
    } else if (r == LISTFILTER_SUBSTR && f->n_sub < LISTFILTER_MAX_ROWS) {
        f->sub[f->n_sub++] = index;
    }
}

void listfilter_end(listfilter_t *f)
{
    f->n = f->n_prefix;
    for (uint8_t i = 0; i < f->n_sub && f->n < LISTFILTER_MAX_ROWS; i++) {
        f->idx[f->n++] = f->sub[i];
    }
}

const char *listfilter_footer(const listfilter_t *f, char *out, size_t cap)
{
    snprintf(out, cap, "/%s_", f->q);
    return out;
}
