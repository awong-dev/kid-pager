#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "PagerAtLine.h"

static void check(const char *in, const char *want)
{
    char buf[128];
    size_t len = strlen(in);
    memcpy(buf, in, len);
    size_t out = pager_at_line_normalize(buf, len, sizeof(buf) - 1);
    buf[out] = '\0';
    if (strcmp(buf, want) != 0) {
        printf("FAIL: \"%s\" -> \"%s\", want \"%s\"\n", in, buf, want);
        assert(0);
    }
}

int main(void)
{
    /* MQTT lines: no spaces outside quotes */
    check("+SQNSMQTTONCONNECT: 0,-5", "+SQNSMQTTONCONNECT:0,-5");
    check("+SQNSMQTTONCONNECT:0,0", "+SQNSMQTTONCONNECT:0,0");
    check("+SQNSMQTTONDISCONNECT: 0, -7", "+SQNSMQTTONDISCONNECT:0,-7");
    check("+SQNSMQTTONSUBSCRIBE: 0, \"pager/a b/down\", 0", "+SQNSMQTTONSUBSCRIBE:0,\"pager/a b/down\",0");
    check("+SQNSMQTTONMESSAGE:\t0,\"t\",12,1,7", "+SQNSMQTTONMESSAGE:0,\"t\",12,1,7");
    check("+SQNSMQTTPUBLISH: 12", "+SQNSMQTTPUBLISH:12");
    check("+SQNSMQTTONPUBLISH: 0,12,0", "+SQNSMQTTONPUBLISH:0,12,0");

    /* every other header: exactly one space after the colon, data untouched */
    check("+CEREG:5", "+CEREG: 5");
    check("+CEREG: 5", "+CEREG: 5");
    check("+CEREG:   5,\"9111\"", "+CEREG: 5,\"9111\"");
    check("+CEREG:\t5", "+CEREG: 5");
    check("+CME ERROR:4", "+CME ERROR: 4");
    check("+SQNMONI: AT&T Cc:310 Nc:410", "+SQNMONI: AT&T Cc:310 Nc:410");
    check("+SQNSRECV: 1,4\r\n a b", "+SQNSRECV: 1,4\r\n a b");
    check("+CESQ:", "+CESQ: ");

    /* not a header: left alone */
    check("OK", "OK");
    check("> ", "> ");
    check("ERROR", "ERROR");
    check("+a:b", "+a:b");
    check("+A:b", "+A:b");
    check("hello: world", "hello: world");
    check("+12 345 678", "+12 345 678");
    check("+ABCDEFGHIJKLMNOPQRSTUVWXYZ:1", "+ABCDEFGHIJKLMNOPQRSTUVWXYZ:1");
    check("", "");

    /* no room to insert: unchanged */
    char full[] = "+CEREG:5";
    assert(pager_at_line_normalize(full, 8, 8) == 8 && memcmp(full, "+CEREG:5", 8) == 0);

    printf("test_atline: ok\n");
    return 0;
}
