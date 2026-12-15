#include "loop.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    unsigned decisions, calls;
} Counter;

static Message decide(void *state, Message input)
{
    Counter *counter = state;
    ++counter->decisions;
    switch (input.kind) {
    case QUESTION:
        assert(!strcmp(input.text, "build?"));
        return (Message){CALL, "first"};
    case TOOL_ERROR:
        assert(!strcmp(input.text, "missing"));
        return (Message){CALL, "second"};
    default:
        assert(input.kind == RESULT);
        return (Message){ANSWER, input.text};
    }
}

static Message lookup(void *state, Message input)
{
    Counter *counter = state;
    ++counter->calls;
    assert(input.kind == CALL);
    if (!strcmp(input.text, "first"))
        return (Message){TOOL_ERROR, "missing"};
    assert(!strcmp(input.text, "second"));
    return (Message){RESULT, "make"};
}

static Message repeat(void *state, Message input)
{
    (void)input;
    ++((Counter *)state)->decisions;
    return (Message){CALL, "first"};
}

int main(void)
{
    Counter c = {0};
    Message answer = run_loop("build?", decide, lookup, &c, 2);
    assert(answer.kind == ANSWER && !strcmp(answer.text, "make"));
    assert(c.calls == 2 && c.decisions == 3);
    c = (Counter){0};
    assert(run_loop("build?", repeat, lookup, &c, 3).kind == FAILURE);
    assert(c.calls == 3 && c.decisions == 4);
    c = (Counter){0};
    assert(run_loop("build?", repeat, lookup, &c, 0).kind == FAILURE);
    assert(c.calls == 0 && c.decisions == 1);
    puts("loop tests passed");
}
