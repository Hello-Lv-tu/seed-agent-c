#include "model.h"
#include "http.h"
#include "json.h"
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static const char *response;
static char *sent;
static size_t wire_bytes;
static int rewrites;
static char *previous;

/* All policies replay the same tool calls, answers and failures, with no API. */
char *post_chat(const char *base, const char *key, const char *body, unsigned timeout_s)
{
    assert(timeout_s == 120);
    (void)base;
    (void)key;
    free(sent);
    sent = strdup(body);
    assert(sent);
    Json *root = json_parse(sent);
    assert(root);
    Json *messages = field(root, "messages");
    assert(messages && !strcmp(string_field(messages->child, "content"), "immutable task"));
    wire_bytes += strlen(sent);
    if (previous && strncmp(previous, messages->raw, strlen(previous))) ++rewrites;
    free(previous);
    previous = strndup(messages->raw, messages->len - 1);
    assert(previous);
    Json *pending = NULL;
    for (Json *p = messages->child; p; p = p->next) {
        const char *role = string_field(p, "role");
        if (pending) {
            assert(!strcmp(role, "tool"));
            assert(!strcmp(string_field(pending, "id"), string_field(p, "tool_call_id")));
            pending = pending->next;
        } else {
            assert(strcmp(role, "tool"));
            Json *calls = field(p, "tool_calls");
            if (calls) {
                pending = calls->child;
                for (Json *call = pending; call; call = call->next) {
                    Json *args = json_parse(string_field(field(call, "function"), "arguments"));
                    assert(args);
                    json_free(args);
                }
            }
        }
    }
    assert(!pending);
    json_free(root);
    return strdup(response);
}

static const char call[] =
    "{\"choices\":[{\"finish_reason\":\"tool_calls\",\"message\":{"
    "\"role\":\"assistant\",\"tool_calls\":[{\"id\":\"one\",\"type\":\"function\","
    "\"function\":{\"name\":\"read_file\",\"arguments\":\"{\\\"path\\\":\\\"a\\\"}\"}}]}}]}";
static const char before[] =
    "{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{\"role\":\"assistant\","
    "\"content\":\"outdated conclusion\"}}]}";
static const char after[] =
    "{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{\"role\":\"assistant\","
    "\"content\":\"corrected conclusion\"}}]}";

static void start_read(Model *m, const char *question)
{
    response = call;
    Message a = model_step(m, (Message){QUESTION, question});
    assert(a.kind == CALL && !strcmp(a.text, "a"));
}

static void replay(const char *policy, const char *limit, int compact, int invalidate)
{
    assert(!setenv("SEED_CONTEXT", policy, 1));
    assert(!setenv("SEED_RECENT_BYTES", limit, 1));
    char *paths[] = {"a"};
    Model *m = model_open(paths, 1);
    assert(m);
    start_read(m, "immutable task");
    response = before;
    assert(model_step(m, (Message){RESULT, "old file bytes"}).kind == ANSWER);
    start_read(m, "unchanged");
    assert(strstr(sent, "outdated conclusion"));
    assert(!!strstr(sent, "old file bytes") == !compact);
    response = "{";
    assert(model_step(m, (Message){RESULT, "old file bytes"}).kind == FAILURE);
    assert(strstr(sent, "outdated conclusion"));

    start_read(m, "read error");
    response = "{";
    assert(model_step(m, (Message){TOOL_ERROR, "temporarily unavailable"}).kind == FAILURE);
    assert(strstr(sent, "outdated conclusion"));

    start_read(m, "aborted revision");
    response = "{";
    assert(model_step(m, (Message){RESULT, "uncommitted data"}).kind == FAILURE);
    assert(!!strstr(sent, "outdated conclusion") == !invalidate);
    start_read(m, "final revision");
    assert(strstr(sent, "outdated conclusion"));
    assert(!strstr(sent, "uncommitted data") && !strstr(sent, "aborted revision"));
    response = after;
    assert(model_step(m, (Message){RESULT, "new file bytes"}).kind == ANSWER);
    assert(strstr(sent, "new file bytes"));
    assert(!!strstr(sent, "outdated conclusion") == !invalidate);
    if (invalidate) assert(!strstr(sent, "old file bytes"));

    assert(model_step(m, (Message){QUESTION, "check again"}).kind == ANSWER);
    assert(strstr(sent, "corrected conclusion"));
    assert(!!strstr(sent, "outdated conclusion") == !invalidate);
    assert(!!strstr(sent, "new file bytes") == !compact);
    model_close(m);
}

static void notebook(void)
{
    assert(!setenv("SEED_CONTEXT", "notebook", 1));
    assert(!setenv("SEED_RECENT_BYTES", "1", 1));
    char *paths[] = {"a"};
    Model *m = model_open(paths, 1);
    assert(m && !model_verified(m));
    start_read(m, "immutable task");
    response = before;
    assert(model_step(m, (Message){RESULT, "keep unresolved"}).kind == ANSWER);
    start_read(m, "repair");
    assert(strstr(sent, "keep unresolved"));
    assert(!model_verified(m));
    response = after;
    assert(model_step(m, (Message){RESULT, "discard only after pass"}).kind == ANSWER);
    assert(strstr(sent, "discard only after pass"));
    assert(model_verified(m) && !model_verified(m));
    assert(model_step(m, (Message){QUESTION, "next step"}).kind == ANSWER);
    assert(strstr(sent, "keep unresolved") && strstr(sent, "corrected conclusion"));
    assert(strstr(sent, "repair") && !strstr(sent, "discard only after pass"));
    assert(!model_verified(m));
    start_read(m, "failed request");
    response = "{";
    assert(model_step(m, (Message){RESULT, "no commit"}).kind == FAILURE);
    assert(!model_verified(m));
    model_close(m);
}

static const char *snapshot(void *state, const char *path)
{
    const char **version = state;
    return !strcmp(path, "a") ? *version : "stable header";
}

static void versions(int defer)
{
    assert(!setenv("SEED_CONTEXT", "latest", 1));
    assert(!setenv("SEED_RECENT_BYTES", defer ? "4096" : "1", 1));
    char *paths[] = {"a", "b"};
    Model *m = model_open(paths, 2);
    const char *version = "obsolete V1";
    assert(m);
    model_enable_command(m, 15, 0, 120);
    assert(model_watch(m, snapshot, &version));
    response = "{\"choices\":[{\"finish_reason\":\"tool_calls\",\"message\":{"
        "\"role\":\"assistant\",\"tool_calls\":["
        "{\"id\":\"a\",\"type\":\"function\",\"function\":{\"name\":\"read_file\","
        "\"arguments\":\"{\\\"path\\\":\\\"a\\\"}\"}},"
        "{\"id\":\"b\",\"type\":\"function\",\"function\":{\"name\":\"read_file\","
        "\"arguments\":\"{\\\"path\\\":\\\"b\\\"}\"}}]}}]}";
    assert(model_step(m, (Message){QUESTION, "immutable task"}).kind == CALL);
    assert(!strstr(sent, "obsolete V1"));
    assert(model_step(m, (Message){RESULT, version}).kind == CALL);
    response = "{\"choices\":[{\"finish_reason\":\"tool_calls\",\"message\":{"
        "\"role\":\"assistant\",\"tool_calls\":[{\"id\":\"cmd\",\"type\":\"function\","
        "\"function\":{\"name\":\"run_command\",\"arguments\":\"{\\\"command\\\":\\\"build script\\\"}\"}}]}}]}";
    assert(model_step(m, (Message){RESULT, "stable header"}).kind == CALL);
    assert(model_step(m, (Message){RESULT, "test V1 passed"}).kind == CALL);
    assert(strstr(sent, "test V1 passed") && !strstr(sent, "需复验"));
    version = "intermediate V2";
    assert(model_step(m, (Message){RESULT, "test V2 failed"}).kind == CALL);
    assert(strstr(sent, "stable header") && strstr(sent, "需复验"));
    assert(strstr(sent, "intermediate V2") && strstr(sent, "test V2 failed"));
    assert(!!strstr(sent, "obsolete V1") == defer);
    assert(!!strstr(sent, "test V1 passed") == defer);
    version = "current V3\n\"quoted\"";
    response = after;
    assert(model_step(m, (Message){RESULT, "test V3 passed"}).kind == ANSWER);
    assert(strstr(sent, "current V3") && strstr(sent, "test V3 passed"));
    assert(model_step(m, (Message){QUESTION, "next phase"}).kind == ANSWER);
    assert(!strstr(sent, "obsolete V1") && !strstr(sent, "intermediate V2"));
    assert(!strstr(sent, "test V1 passed") && !strstr(sent, "test V2 failed"));
    assert(strstr(sent, "stable header") && strstr(sent, "current V3"));
    assert(strstr(sent, "corrected conclusion") && strstr(sent, "test V3 passed"));
    assert(!strstr(sent, "build script"));
    version = "external V4";
    assert(model_step(m, (Message){QUESTION, "external edit"}).kind == ANSWER);
    assert(strstr(sent, "external V4") && !strstr(sent, "current V3"));
    assert(!strstr(sent, "test V3 passed") && strstr(sent, "stable header"));
    version = NULL;
    assert(model_step(m, (Message){QUESTION, "unreadable"}).kind == FAILURE);
    model_close(m);
}

/* Same edits, file reads and test results in every policy. Count body bytes
 * and changes to already sent message prefixes, never infer billed tokens. */
static void compare_edits(const char *policy, const char *threshold, int expected)
{
    assert(!setenv("SEED_CONTEXT", policy, 1));
    assert(!setenv("SEED_RECENT_BYTES", threshold, 1));
    char *paths[] = {"a"};
    Model *m = model_open(paths, 1);
    assert(m);
    char file[1025];
    memset(file, 'x', sizeof file - 1);
    file[sizeof file - 1] = 0;
    const char *version = file;
    model_enable_command(m, 30, 0, 120);
    assert(model_watch(m, snapshot, &version));
    wire_bytes = 0;
    rewrites = 0;
    free(previous);
    previous = NULL;
    start_read(m, "immutable task");
    for (int i = 0; i < 4; i++) {
        response = "{\"choices\":[{\"finish_reason\":\"tool_calls\",\"message\":{"
            "\"role\":\"assistant\",\"tool_calls\":[{\"id\":\"cmd\",\"type\":\"function\","
            "\"function\":{\"name\":\"run_command\",\"arguments\":\"{\\\"command\\\":\\\"edit and test\\\"}\"}}]}}]}";
        assert(model_step(m, (Message){RESULT, file}).kind == CALL);
        file[0] = (char)('A' + i);
        response = call;
        assert(model_step(m, (Message){RESULT, "test passed"}).kind == CALL);
    }
    response = after;
    assert(model_step(m, (Message){RESULT, file}).kind == ANSWER);
    assert(model_step(m, (Message){QUESTION, "next phase"}).kind == ANSWER);
    assert(strstr(sent, file));
    if (strcmp(policy, "linear")) {
        assert(!strstr(sent, "Axxxxxxxxxxxx"));
        assert(!strstr(sent, "Bxxxxxxxxxxxx"));
        assert(!strstr(sent, "Cxxxxxxxxxxxx"));
    }
    printf("edit replay %s/%s bytes=%zu prefix_rewrites=%d\n",
           policy, threshold, wire_bytes, rewrites);
    if (!expected) assert(!rewrites);
    else assert(rewrites > 0);
    model_close(m);
}

/* Fixed three-stage trace including a regression check in every arm. */
static void staged(const char *policy, const char *limit, int compress)
{
    assert(!setenv("SEED_CONTEXT", policy, 1));
    assert(!setenv("SEED_RECENT_BYTES", limit, 1));
    char *paths[] = {"a", "b"};
    Model *m = model_open(paths, 2);
    char file[1024];
    memset(file, 'x', sizeof file);
    file[sizeof file - 3] = '\n';
    file[sizeof file - 2] = 'A';
    file[sizeof file - 1] = 0;
    const char *version = file;
    assert(m);
    model_enable_command(m, 30, 0, 120);
    assert(model_watch(m, snapshot, &version));
    wire_bytes = 0;
    rewrites = 0;
    free(previous);
    previous = NULL;
    for (int i = 0; i < 3; ++i) {
        if (!strcmp(policy, "focus")) assert(model_focus(m, i == 1 ? 2 : 1));
        start_read(m, i == 0 ? "immutable task" : i == 1 ? "second issue" : "return to first");
        response = "{\"choices\":[{\"finish_reason\":\"tool_calls\",\"message\":{"
            "\"role\":\"assistant\",\"tool_calls\":[{\"id\":\"cmd\",\"type\":\"function\","
            "\"function\":{\"name\":\"run_command\",\"arguments\":\"{\\\"command\\\":\\\"edit and test\\\"}\"}}]}}]}";
        assert(model_step(m, (Message){RESULT, file}).kind == CALL);
        file[sizeof file - 2]++;
        response = after;
        assert(model_step(m, (Message){RESULT, "regression passed"}).kind == ANSWER);
        assert(strstr(sent, "regression passed"));
        if (!strcmp(policy, "state")) {
            char tail[] = "xxxx\\u000aA";
            tail[sizeof tail - 2] = file[sizeof file - 2];
            assert(strstr(sent, tail));
            assert(!!strstr(sent, "xxxx\\u000aA") == (!compress || !i));
        }
    }
    assert((rewrites > 0) == compress);
    printf("staged %s/%s bytes=%zu prefix_rewrites=%d\n", policy, limit, wire_bytes, rewrites);
    model_close(m);
}

static void switch_issues(const char *policy, int focus)
{
    assert(!setenv("SEED_CONTEXT", policy, 1));
    char *paths[] = {"a"};
    Model *m = model_open(paths, 1);
    assert(m);
    if (focus) assert(model_focus(m, 1));
    start_read(m, "immutable task");
    response = before;
    assert(model_step(m, (Message){RESULT, "issue-one-data"}).kind == ANSWER);
    if (focus) assert(model_focus(m, 2));
    start_read(m, "another issue");
    assert(!!strstr(sent, "issue-one-data") != focus);
    response = after;
    assert(model_step(m, (Message){RESULT, "issue-two-data"}).kind == ANSWER);
    if (focus) assert(model_focus(m, 1));
    assert(model_step(m, (Message){QUESTION, "resume"}).kind == ANSWER);
    assert(!!strstr(sent, "issue-one-data") == focus);
    assert(!!strstr(sent, "issue-two-data") != focus);
    assert(strstr(sent, "outdated conclusion") && strstr(sent, "corrected conclusion"));
    model_close(m);
}

static void delta(void)
{
    assert(!setenv("SEED_CONTEXT", "delta", 1));
    char *paths[] = {"a"};
    Model *m = model_open(paths, 1);
    assert(m);
    const char *head = "/* stable header long enough to make line patches worthwhile "
                       "and to verify the common prefix and suffix are not duplicated */\n";
    char file[512];
    const char *version = file;
    snprintf(file, sizeof file, "%sint x;\n", head);
    model_enable_command(m, 32, 0, 120);
    assert(model_watch(m, snapshot, &version));
    start_read(m, "immutable task");
    assert(!strstr(sent, "stable header"));
    response = after;
    assert(model_step(m, (Message){RESULT, file}).kind == ANSWER);
    const char *cases[] = {"// 中文\n%sint x;\n", "%sint x;\n", "%sint y;", "%sint z;"};
    const char *want[] = {"从第1行起删除0行", "从第1行起删除1行", "从第2行起删除1行", "当前全文"};
    for (int i = 0; i < 4; ++i) {
        snprintf(file, sizeof file, cases[i], head);
        assert(model_step(m, (Message){QUESTION, "edit"}).kind == ANSWER);
        const char *last = strstr(sent, "stable header");
        assert(last && strstr(last, want[i]));
        assert(!!strstr(last + 1, "stable header") == (i == 3));
    }
    model_close(m);
}

int main(void)
{
    char profile[] = "/tmp/seed-context-XXXXXX";
    int fd = mkstemp(profile);
    assert(fd >= 0);
    FILE *f = fdopen(fd, "w");
    assert(f);
    fputs("https://example.invalid/v1\nmock\ntest-only\n", f);
    assert(!fclose(f));
    assert(!setenv("SEED_PROFILE", profile, 1));
    replay("linear", "1", 0, 0);
    replay("reset", "1", 1, 0);
    replay("evidence", "1", 1, 1);
    replay("evidence", "8192", 0, 1);
    notebook();
    versions(1);
    versions(0);
    compare_edits("linear", "4096", 0);
    compare_edits("latest", "1", 1);
    int eager = rewrites;
    compare_edits("latest", "4096", 1);
    assert(rewrites < eager);
    switch_issues("focus", 1);
    switch_issues("tiered", 0);
    delta();
    staged("linear", "4096", 0);
    staged("latest", "4096", 1);
    staged("delta", "4096", 0);
    staged("focus", "4096", 1);
    staged("state", "3145728", 0);
    staged("state", "4096", 1);
    free(previous);
    assert(!unlink(profile));
    free(sent);
    puts("context replay passed");
}
