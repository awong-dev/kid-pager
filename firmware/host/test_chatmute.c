/* test_chatmute.c — chatmute.c's pure table core. */
#include <stdio.h>
#include <string.h>

#include "chatmute.h"

static int g_failures = 0;
#define CHECK(cond, ...)                                  \
    do {                                                  \
        if (!(cond)) {                                    \
            printf("FAIL %s:%d: ", __FILE__, __LINE__);   \
            printf(__VA_ARGS__);                          \
            printf("\n");                                 \
            g_failures++;                                 \
        }                                                 \
    } while (0)

int main(void)
{
    chatmute_tbl_t t;
    memset(&t, 0, sizeof(t));

    CHECK(!chatmute_tbl_has(&t, "dad"), "empty table mutes nothing");
    CHECK(!chatmute_tbl_has(&t, NULL) && !chatmute_tbl_has(&t, ""), "no alias is never muted");
    CHECK(chatmute_tbl_set(&t, "dad", true), "mute changes the table");
    CHECK(!chatmute_tbl_set(&t, "dad", true), "muting twice is a no-op");
    CHECK(chatmute_tbl_has(&t, "dad") && !chatmute_tbl_has(&t, "mom"), "only dad is muted");
    CHECK(!chatmute_tbl_set(&t, "mom", false), "unmuting an unmuted peer is a no-op");
    CHECK(chatmute_tbl_set(&t, "mom", true) && t.n == 2, "second peer");
    CHECK(chatmute_tbl_set(&t, "dad", false), "unmute changes the table");
    CHECK(t.n == 1 && !chatmute_tbl_has(&t, "dad") && chatmute_tbl_has(&t, "mom"), "mom survives the removal");

    memset(&t, 0, sizeof(t));
    for (int i = 0; i < CHATMUTE_MAX; i++) {
        char a[8];
        snprintf(a, sizeof(a), "p%d", i);
        CHECK(chatmute_tbl_set(&t, a, true), "fill %d", i);
    }
    CHECK(!chatmute_tbl_set(&t, "extra", true) && !chatmute_tbl_has(&t, "extra"), "a full table refuses");
    CHECK(chatmute_tbl_has(&t, "p0") && chatmute_tbl_has(&t, "p15"), "full table keeps its entries");

    if (g_failures) {
        printf("test_chatmute: %d failure(s)\n", g_failures);
        return 1;
    }
    printf("test_chatmute: ok\n");
    return 0;
}
