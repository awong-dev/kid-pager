// Type-to-filter for list screens: a short query, and the list rows that match it, ordered with
// rows that start with the query first and rows that only contain it after.
#ifndef LISTFILTER_H
#define LISTFILTER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define LISTFILTER_QUERY_MAX 17 /* 16 bytes + NUL */
#define LISTFILTER_MAX_ROWS 48

typedef enum {
    LISTFILTER_NONE = 0,
    LISTFILTER_SUBSTR,
    LISTFILTER_PREFIX,
} listfilter_rank_t;

typedef struct {
    char q[LISTFILTER_QUERY_MAX];
    uint8_t qlen;
    uint8_t n;                         /* rows in idx[] */
    uint8_t n_prefix;                  /* building: prefix rows so far */
    uint8_t idx[LISTFILTER_MAX_ROWS];  /* source indices, prefix matches first */
    uint8_t sub[LISTFILTER_MAX_ROWS];  /* building: substring-only rows */
    uint8_t n_sub;
} listfilter_t;

// ASCII case-insensitive. An empty query matches everything as LISTFILTER_PREFIX.
listfilter_rank_t listfilter_rank(const char *text, const char *query);

void listfilter_clear(listfilter_t *f);
bool listfilter_active(const listfilter_t *f);
// Appends one printable byte; false when the query is full.
bool listfilter_push(listfilter_t *f, char c);
// Removes the last byte; false when the query was already empty.
bool listfilter_pop(listfilter_t *f);

// Rebuild the row map: begin, offer each source row in list order with up to two texts (alt may be
// NULL), end. Order within each group follows the offer order.
void listfilter_begin(listfilter_t *f);
void listfilter_offer(listfilter_t *f, uint8_t index, const char *text, const char *alt);
void listfilter_end(listfilter_t *f);

// "/query_" for the footer; returns out.
const char *listfilter_footer(const listfilter_t *f, char *out, size_t cap);

#endif
