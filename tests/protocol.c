#include "http.h"
#include "json.h"
#include <assert.h>
#include <stdlib.h>
#include <string.h>

int main(void)
{
    const char *source = "{\"a\":\"\\u4e2d\\ud83d\\ude00\\n\\\"\\\\\",\"b\":\"\","
                         "\"c\":[true,false,null,-20.7e+8]}";
    Json *root = json_parse(source);
    assert(root && !strcmp(string_field(root, "a"), "中😀\n\"\\"));
    assert(!strcmp(string_field(root, "b"), ""));
    assert(field(root, "c")->child->next);
    char *encoded = NULL;
    size_t size = 0;
    FILE *out = open_memstream(&encoded, &size);
    assert(out);
    quote(out, string_field(root, "a"));
    assert(!fclose(out));
    Json *copy = json_parse(encoded);
    assert(copy && !strcmp(copy->text, string_field(root, "a")));
    json_free(copy);
    free(encoded);
    json_free(root);

    const char *bad[] = {"", "[", "-x", "1e+", "01", "[1,]", "{\"a\":0,\"a\":2}",
                         "\"\\u0000\"", "\"\\uD800\"", "\"\\uDC00\"", "\"\\u123\"",
                         "\"abc\\", "\"\\q\"", "false true", "\"\n\"", NULL};
    for (int i = 0; bad[i]; ++i) assert(!json_parse(bad[i]));
    for (size_t i = 0; i < strlen(source); ++i) {
        char *prefix = strndup(source, i);
        assert(!json_parse(prefix));
        free(prefix);
    }
    char full[] = "HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\n{}";
    assert(!strcmp(http_body(full, 0), "{}"));
    char chunk[] = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                   "1;test=1\r\n{\r\n1\r\n}\r\n0\r\n\r\n";
    assert(!strcmp(http_body(chunk, 0), "{}"));
    char cut[] = "HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n{}";
    assert(!http_body(cut, 1));
    char cut2[] = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}";
    assert(!http_body(cut2, 0));
    char ambig[] = "HTTP/1.1 200 OK\r\nContent-Length: 0\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n";
    assert(!http_body(ambig, 1));
    char close[] = "HTTP/1.1 200 OK\r\n\r\n{}";
    assert(!http_body(close, 0));
    assert(!post_chat("http://localhost", "x", "{}", 120));
    assert(!post_chat("https://example.invalid", "x\nheader", "{}", 120));
    puts("protocol tests passed");
}
