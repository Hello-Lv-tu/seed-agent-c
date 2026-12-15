/* Link instead of HTTP for a fixed two-command lab replay. */
#include "http.h"
#include "json.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

char *post_chat(const char *base, const char *key, const char *body, unsigned timeout_s)
{
    (void)base;
    (void)key;
    (void)timeout_s;
    static unsigned turn;
    Json *r = json_parse(body);
    assert(r);
    Json *last = field(r, "messages")->child;
    while (last->next) last = last->next;
    if (turn) {
        assert(!strcmp(string_field(last, "role"), "tool"));
        puts(body);
    }
    json_free(r);
    if (++turn > 2)
        return strdup("{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{"
                      "\"role\":\"assistant\",\"content\":\"done\"}}]}");
    const char *cmd = turn == 1 ? "bash /task/sample.sh" :
        "test ! -w /journal/output-1.txt && head -c 3000 /journal/output-1.txt && grep -n marker /journal/output-1.txt";
    const char *view = turn == 1 ? getenv("SEED_MOCK_VIEW") : NULL;
    char option[80] = "";
    if (view) snprintf(option, sizeof option, ",\\\"view\\\":\\\"%s\\\"", view);
    char reply[600];
    snprintf(reply, sizeof reply, "{\"choices\":[{\"finish_reason\":\"tool_calls\","
        "\"message\":{\"role\":\"assistant\",\"tool_calls\":[{\"id\":\"t%u\","
        "\"type\":\"function\",\"function\":{\"name\":\"run_command\","
        "\"arguments\":\"{\\\"command\\\":\\\"%s\\\"%s}\"}}]}}]}", turn, cmd, option);
    return strdup(reply);
}
