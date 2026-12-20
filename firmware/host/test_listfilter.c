#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "listfilter.h"

static void build(listfilter_t *f, const char *const *names, const char *const *alts, int n)
{
    listfilter_begin(f);
    for (int i = 0; i < n; i++) {
        listfilter_offer(f, (uint8_t) i, names[i], alts ? alts[i] : NULL);
    }
    listfilter_end(f);
}

int main(void)
{
    assert(listfilter_rank("Hannah", "") == LISTFILTER_PREFIX);
    assert(listfilter_rank("Hannah", "han") == LISTFILTER_PREFIX);
    assert(listfilter_rank("Hannah", "HAN") == LISTFILTER_PREFIX);
    assert(listfilter_rank("Hannah", "nah") == LISTFILTER_SUBSTR);
    assert(listfilter_rank("Hannah", "ann") == LISTFILTER_SUBSTR);
    assert(listfilter_rank("Hannah", "x") == LISTFILTER_NONE);
    assert(listfilter_rank("Han", "hannah") == LISTFILTER_NONE);
    assert(listfilter_rank("", "a") == LISTFILTER_NONE);
    assert(listfilter_rank(NULL, "a") == LISTFILTER_NONE);
    assert(listfilter_rank("Joy Tung", "y t") == LISTFILTER_SUBSTR);

    static const char *const names[] = {"Albert", "Greta", "Hannah", "Joy", "Joy Tung", "Mary Jo", "Bjorn"};
    listfilter_t f;
    listfilter_clear(&f);
    assert(!listfilter_active(&f));

    /* empty query: every row, in list order */
    build(&f, names, NULL, 7);
    assert(f.n == 7);
    for (int i = 0; i < 7; i++) {
        assert(f.idx[i] == i);
    }

    /* "jo": rows that start with it first (list order), then rows that only contain it */
    assert(listfilter_push(&f, 'j') && listfilter_push(&f, 'o'));
    assert(listfilter_active(&f));
    build(&f, names, NULL, 7);
    assert(f.n == 4);
    assert(f.idx[0] == 3 && f.idx[1] == 4 && f.idx[2] == 5 && f.idx[3] == 6);

    /* a second text can match: prefix on either wins */
    static const char *const alts[] = {"jojo", NULL, "x_jo", NULL, NULL, NULL, NULL};
    build(&f, names, alts, 7);
    assert(f.n == 6);
    assert(f.idx[0] == 0 && f.idx[1] == 3 && f.idx[2] == 4);
    assert(f.idx[3] == 2 && f.idx[4] == 5 && f.idx[5] == 6);

    /* no match */
    assert(listfilter_push(&f, 'z'));
    build(&f, names, NULL, 7);
    assert(f.n == 0);

    /* backspace widens again; empty pops report false */
    assert(listfilter_pop(&f));
    build(&f, names, NULL, 7);
    assert(f.n == 4);
    assert(listfilter_pop(&f) && listfilter_pop(&f) && !listfilter_pop(&f));

    /* the query is capped at 16 bytes */
    for (int i = 0; i < 16; i++) {
        assert(listfilter_push(&f, 'a'));
    }
    assert(!listfilter_push(&f, 'a'));
    char out[24];
    assert(strcmp(listfilter_footer(&f, out, sizeof(out)), "/aaaaaaaaaaaaaaaa_") == 0);

    printf("test_listfilter: ok\n");
    return 0;
}
