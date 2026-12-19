// Chat settings for one peer, opened from Home with "s": notifications on/off and archive.

#include "ui.h"
#include "archive.h"
#include "book.h"
#include "chatmute.h"

#include <stdio.h>
#include <string.h>

typedef enum { CROW_NOTIFY = 0, CROW_ARCHIVE, CROW_COUNT } chatset_row_t;

static char s_alias[CHATMUTE_ALIAS_MAX];
static int64_t s_newest_ts = 0;
static int s_sel = 0;

void scr_chatset_open(const char *alias, int64_t newest_ts)
{
    strncpy(s_alias, alias, sizeof(s_alias) - 1);
    s_alias[sizeof(s_alias) - 1] = '\0';
    s_newest_ts = newest_ts;
    s_sel = 0;
    ui_push(&g_scr_chatset);
}

static void chatset_on_key(input_key_t key)
{
    switch (key.type) {
    case INPUT_KEY_UP:
        if (s_sel > 0) {
            s_sel--;
        }
        break;
    case INPUT_KEY_DOWN:
        if (s_sel < CROW_COUNT - 1) {
            s_sel++;
        }
        break;
    case INPUT_KEY_ENTER:
        if (s_sel == CROW_NOTIFY) {
            if (!chatmute_set(s_alias, !chatmute_is_muted(s_alias))) {
                ui_show_toast("too many muted chats");
            }
        } else {
            archive_set(s_alias, s_newest_ts); // NVS write if changed
            ui_pop();
            ui_show_toast("Archived");
        }
        break;
    case INPUT_KEY_ESC:
        ui_pop();
        break;
    default:
        break;
    }
}

static void chatset_render(void)
{
    const int sz = GFX_FONT_NORMAL;
    int y = UI_BODY_TOP + 2;
    char nick[BOOK_NICK_MAX];
    int x = gfx_text(0, y, sz, "Chat: ");
    gfx_text(x, y, sz, book_display_name(s_alias, nick, sizeof(nick)));
    y = ui_row_advance(y, false);
    ui_draw_row_separator(y);
    y = ui_row_advance(y, true);

    for (int r = 0; r < CROW_COUNT; r++) {
        if (r == s_sel) {
            gfx_text(0, y, sz, ">");
        }
        if (r == CROW_NOTIFY) {
            gfx_text(10, y, sz, chatmute_is_muted(s_alias) ? "Notifications: off" : "Notifications: on");
        } else {
            gfx_text(10, y, sz, "Archive chat");
        }
        y = ui_row_advance(y, false);
    }
    gfx_text(0, UI_FOOTER_Y, sz, "up/down move  enter select  esc back");
}

const ui_screen_t g_scr_chatset = {
    .name = "chatset",
    .render = chatset_render,
    .on_key = chatset_on_key,
};
