/* PAGER PATCH: 1.27 -- one canonical spacing for "+NAME:" lines before the prefix matchers run.
 * The modem is not consistent: a failed connect arrives as "+SQNSMQTTONCONNECT: 0,-5" while a
 * successful one is "+SQNSMQTTONCONNECT:0,0". Plain C so the host tests can include it. */
#ifndef PAGER_AT_LINE_H
#define PAGER_AT_LINE_H

#include <stdbool.h>
#include <stddef.h>
#include <string.h>

#define PAGER_AT_NAME_MAX 24u

/* Offset of the ':' ending a "+NAME" header ([A-Z0-9 ] only, e.g. "+CME ERROR"), or 0 for none. */
static inline size_t pager_at_header_colon(const char *d, size_t len)
{
    if (len < 4 || d[0] != '+') {
        return 0;
    }
    for (size_t i = 1; i < len && i <= PAGER_AT_NAME_MAX; i++) {
        char c = d[i];
        if (c == ':') {
            return i >= 3 ? i : 0;
        }
        if (!((c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == ' ')) {
            return 0;
        }
    }
    return 0;
}

/* Rewrites the line in place and returns its new length (at most len + 1, never above cap).
 * "+SQNSMQTT..." lines lose every space and tab outside double quotes, which is the form their
 * matchers expect. Every other "+NAME:" line gets exactly one space after the colon. Lines without
 * a "+NAME:" header (payloads, "OK", prompts) are left alone. */
static inline size_t pager_at_line_normalize(char *d, size_t len, size_t cap)
{
    size_t colon = pager_at_header_colon(d, len);
    if (colon == 0) {
        return len;
    }

    if (len >= 9 && memcmp(d, "+SQNSMQTT", 9) == 0) {
        size_t w = 0;
        bool quoted = false;
        for (size_t r = 0; r < len; r++) {
            char c = d[r];
            if (c == '"') {
                quoted = !quoted;
            }
            if (!quoted && (c == ' ' || c == '\t')) {
                continue;
            }
            d[w++] = c;
        }
        return w;
    }

    size_t after = colon + 1;
    size_t gap = 0;
    while (after + gap < len && (d[after + gap] == ' ' || d[after + gap] == '\t')) {
        gap++;
    }
    if (gap == 1 && d[after] == ' ') {
        return len;
    }
    if (gap == 0) {
        if (len + 1 > cap) {
            return len;
        }
        memmove(d + after + 1, d + after, len - after);
        d[after] = ' ';
        return len + 1;
    }
    d[after] = ' ';
    memmove(d + after + 1, d + after + gap, len - after - gap);
    return len - (gap - 1);
}

#endif
