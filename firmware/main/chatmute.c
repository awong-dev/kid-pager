#include "chatmute.h"

#include <string.h>

static int find(const chatmute_tbl_t *t, const char *alias)
{
    for (int i = 0; i < t->n; i++) {
        if (strncmp(t->alias[i], alias, CHATMUTE_ALIAS_MAX - 1) == 0) {
            return i;
        }
    }
    return -1;
}

bool chatmute_tbl_has(const chatmute_tbl_t *t, const char *alias)
{
    return alias && alias[0] != '\0' && find(t, alias) >= 0;
}

bool chatmute_tbl_set(chatmute_tbl_t *t, const char *alias, bool muted)
{
    if (!alias || alias[0] == '\0') {
        return false;
    }
    int i = find(t, alias);
    if (muted) {
        if (i >= 0 || t->n >= CHATMUTE_MAX) {
            return false;
        }
        memset(t->alias[t->n], 0, CHATMUTE_ALIAS_MAX);
        strncpy(t->alias[t->n], alias, CHATMUTE_ALIAS_MAX - 1);
        t->n++;
        return true;
    }
    if (i < 0) {
        return false;
    }
    memcpy(t->alias[i], t->alias[t->n - 1], CHATMUTE_ALIAS_MAX);
    t->n--;
    return true;
}

#ifdef ESP_PLATFORM

#include "freertos/FreeRTOS.h"
#include "nvs.h"

#define CHATMUTE_NS "chatmute"
#define CHATMUTE_BLOB_VERSION 1u

typedef struct {
    uint32_t layout;
    chatmute_tbl_t tbl;
} chatmute_blob_t;

// The MQTT event task reads the table while the modes task edits it.
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static chatmute_tbl_t s_tbl;

void chatmute_init(void)
{
    memset(&s_tbl, 0, sizeof(s_tbl));
    nvs_handle_t h;
    if (nvs_open(CHATMUTE_NS, NVS_READONLY, &h) != ESP_OK) {
        return;
    }
    chatmute_blob_t tmp;
    size_t len = sizeof(tmp);
    if (nvs_get_blob(h, "blob", &tmp, &len) == ESP_OK && len == sizeof(tmp) &&
        tmp.layout == CHATMUTE_BLOB_VERSION && tmp.tbl.n >= 0 && tmp.tbl.n <= CHATMUTE_MAX) {
        s_tbl = tmp.tbl;
    }
    nvs_close(h);
}

bool chatmute_set(const char *alias, bool muted)
{
    chatmute_blob_t b;
    memset(&b, 0, sizeof(b));
    b.layout = CHATMUTE_BLOB_VERSION;
    portENTER_CRITICAL(&s_mux);
    bool changed = chatmute_tbl_set(&s_tbl, alias, muted);
    bool now = chatmute_tbl_has(&s_tbl, alias);
    b.tbl = s_tbl;
    portEXIT_CRITICAL(&s_mux);
    if (changed) {
        nvs_handle_t h;
        if (nvs_open(CHATMUTE_NS, NVS_READWRITE, &h) == ESP_OK) {
            if (nvs_set_blob(h, "blob", &b, sizeof(b)) == ESP_OK) {
                nvs_commit(h);
            }
            nvs_close(h);
        }
    }
    return now == muted;
}

bool chatmute_is_muted(const char *alias)
{
    portENTER_CRITICAL(&s_mux);
    bool m = chatmute_tbl_has(&s_tbl, alias);
    portEXIT_CRITICAL(&s_mux);
    return m;
}

#endif
