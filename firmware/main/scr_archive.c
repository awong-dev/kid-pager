// scr_archive.c — Home's "Archive Chat": check peers, then "Archive Selected" archives them.

#include "ui.h"
#include "archive.h"
#include "book.h"
#include "listfilter.h"

#include <stdio.h>
#include <string.h>

#define ARCH_VISIBLE_ROWS 5
#define ARCH_MAX_PEERS 16   /* matches HOME_MAX_PEERS */

static char s_alias[ARCH_MAX_PEERS][17];
static int64_t s_ts[ARCH_MAX_PEERS];
static bool s_checked[ARCH_MAX_PEERS];
static int s_n = 0;
static int s_sel = 0; /* 0..s_filter.n-1 = shown peers, s_filter.n = "Archive Selected" */
static listfilter_t s_filter; /* source rows: s_alias[] */

static void rebuild(void)
{
    listfilter_begin(&s_filter);
    for (int i = 0; i < s_n; i++) {
        char nick[BOOK_NICK_MAX];
        listfilter_offer(&s_filter, (uint8_t) i, book_display_name(s_alias[i], nick, sizeof(nick)), NULL);
    }
    listfilter_end(&s_filter);
    if (s_sel > (int) s_filter.n) {
        s_sel = (int) s_filter.n;
    }
}

static void archive_on_event(ui_evt_t evt)
{
    if (evt != UI_EVT_ENTER) {
        return;
    }
    s_n = scr_home_visible_peers(s_alias, s_ts, ARCH_MAX_PEERS);
    memset(s_checked, 0, sizeof(s_checked));
    s_sel = 0;
    listfilter_clear(&s_filter);
}

static void archive_on_key(input_key_t key)
{
    rebuild();
    int shown = (int) s_filter.n;
    switch (key.type) {
    case INPUT_KEY_UP:
        if (s_sel > 0) {
            s_sel--;
        }
        break;
    case INPUT_KEY_DOWN:
        if (s_sel < shown) {
            s_sel++;
        }
        break;
    case INPUT_KEY_CHAR:
        if (listfilter_push(&s_filter, key.ch)) {
            s_sel = 0;
        }
        break;
    case INPUT_KEY_BACKSPACE:
        if (listfilter_pop(&s_filter)) {
            s_sel = 0;
        }
        break;
    case INPUT_KEY_ENTER:
        if (s_sel < shown) {
            int src = s_filter.idx[s_sel];
            s_checked[src] = !s_checked[src];
        } else {
            int done = 0;
            for (int i = 0; i < s_n; i++) {
                if (s_checked[i]) {
                    archive_set(s_alias[i], s_ts[i]); // NVS write if changed
                    done++;
                }
            }
            ui_pop();
            char t[24];
            if (done > 0) {
                snprintf(t, sizeof(t), "Archived %d", done);
            } else {
                snprintf(t, sizeof(t), "Nothing selected");
            }
            ui_show_toast(t);
        }
        break;
    case INPUT_KEY_ESC:
        if (listfilter_active(&s_filter)) {
            listfilter_clear(&s_filter);
            s_sel = 0;
        } else {
            ui_pop();
        }
        break;
    default:
        break;
    }
}

static void archive_render(void)
{
    const int sz = GFX_FONT_NORMAL;
    rebuild();
    int shown = (int) s_filter.n;
    int total = shown + 1;
    int scroll_top = 0;
    if (s_sel >= ARCH_VISIBLE_ROWS) {
        scroll_top = s_sel - ARCH_VISIBLE_ROWS + 1;
    }
    int max_top = (total > ARCH_VISIBLE_ROWS) ? (total - ARCH_VISIBLE_ROWS) : 0;
    if (scroll_top > max_top) {
        scroll_top = max_top;
    }

    int y = UI_BODY_TOP + 2;
    for (int r = scroll_top; r < total && r < scroll_top + ARCH_VISIBLE_ROWS; r++) {
        if (r == s_sel) {
            gfx_text(0, y, sz, ">");
        }
        if (r < shown) {
            int src = s_filter.idx[r];
            char nick[BOOK_NICK_MAX];
            gfx_text(10, y, sz, book_display_name(s_alias[src], nick, sizeof(nick)));
            if (s_checked[src]) {
                gfx_icon(GFX_SCREEN_W - GFX_ICON_W, y + 1, GFX_ICON_CHECK);
            }
        } else {
            gfx_text(10, y, sz, "Archive Selected");
        }
        y = ui_row_advance(y, false);
    }
    if (listfilter_active(&s_filter)) {
        char q[LISTFILTER_QUERY_MAX + 2];
        int x = gfx_text(0, UI_FOOTER_Y, sz, listfilter_footer(&s_filter, q, sizeof(q)));
        gfx_text(x + 12, UI_FOOTER_Y, sz, "enter select   esc clear");
    } else {
        gfx_text(0, UI_FOOTER_Y, sz, "type to filter   enter select   esc back");
    }
}

const ui_screen_t g_scr_archive = {
    .name = "archive",
    .render = archive_render,
    .on_key = archive_on_key,
    .on_event = archive_on_event,
};
