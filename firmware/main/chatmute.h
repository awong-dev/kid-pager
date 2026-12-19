// Device-local per-chat notification mute: a muted peer's messages arrive without beep or vibration.
#pragma once

#include <stdbool.h>

#include "msg.h"

#define CHATMUTE_MAX 16
#define CHATMUTE_ALIAS_MAX MSG_FROM_MAX

typedef struct {
    int n;
    char alias[CHATMUTE_MAX][CHATMUTE_ALIAS_MAX];
} chatmute_tbl_t;

// True iff the table changed; adding to a full table changes nothing.
bool chatmute_tbl_set(chatmute_tbl_t *t, const char *alias, bool muted);
bool chatmute_tbl_has(const chatmute_tbl_t *t, const char *alias);

#ifdef ESP_PLATFORM
void chatmute_init(void);
// False only when muting failed because the table is full. Power effect: one NVS write if changed.
bool chatmute_set(const char *alias, bool muted);
// Callable from any task.
bool chatmute_is_muted(const char *alias);
#endif
