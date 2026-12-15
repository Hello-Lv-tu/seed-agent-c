#include "model.h"
#include "json.h"
#include "http.h"
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int turn, last_request;
static char *sent;
static const char *response;

char *post_chat(const char *base, const char *key, const char *body, unsigned timeout_s)
{
    assert(!strcmp(base, "https://example.invalid/v1"));
    assert(!strcmp(key, "test-only"));
    assert(timeout_s == 120 || timeout_s == 42);
    Json *root = json_parse(body);
    assert(root && !strcmp(string_field(root, "model"), "test-model"));
    Json *msg = field(root, "messages")->child;
    assert(!strcmp(string_field(msg, "content"), "问题\n\"\\"));
    assert((field(root, "tools") == NULL) == last_request);
    free(sent);
    sent = strdup(body);
    assert(sent);
    if (++turn == 2) {
        msg = msg->next;
        assert(!strcmp(string_field(msg, "role"), "assistant"));
        assert(!strcmp(string_field(msg, "extra"), "preserved"));
        msg = msg->next;
        assert(!strcmp(string_field(msg, "tool_call_id"), "one"));
        assert(!strcmp(string_field(msg, "content"), "值\\\n\""));
        msg = msg->next;
        assert(!strcmp(string_field(msg, "tool_call_id"), "two"));
        assert(strstr(string_field(msg, "content"), "not found"));
        assert(!msg->next);
    }
    if (turn == 3 || turn == 4) {
        for (int i = 0; i < 4; ++i) msg = msg->next;
        assert(!strcmp(string_field(msg, "role"), "assistant"));
        assert(!strcmp(string_field(msg, "content"), "完成"));
        msg = msg->next;
        assert(!strcmp(string_field(msg, "role"), "user"));
        assert(!strcmp(string_field(msg, "content"), turn == 3 ? "失败的问题不应保留" : "追问"));
        assert(!msg->next);
    }
    json_free(root);
    return strdup(response);
}

int main(void)
{
    char profile[] = "/tmp/seed-test-XXXXXX";
    int fd = mkstemp(profile);
    assert(fd >= 0);
    FILE *out = fdopen(fd, "w");
    assert(out);
    fputs("https://example.invalid/v1\ntest-model\ntest-only\n", out);
    assert(!fclose(out));
    assert(!setenv("SEED_PROFILE", profile, 1));
    char *files[] = {"a 文", "b"};
    Model *m = model_open(files, 2);
    assert(m);
    response = "{\"choices\":[{\"finish_reason\":\"tool_calls\",\"message\":{"
        "\"role\":\"assistant\",\"extra\":\"preserved\",\"tool_calls\":["
        "{\"id\":\"one\",\"type\":\"function\",\"function\":{\"name\":\"read_file\","
        "\"arguments\":\"{\\\"path\\\":\\\"a 文\\\"}\"}},"
        "{\"id\":\"two\",\"type\":\"function\",\"function\":{\"name\":\"read_file\","
        "\"arguments\":\"{\\\"path\\\":\\\"b\\\"}\"}}]}}]}";
    const char *batch = response;
    Message q = {QUESTION, "问题\n\"\\"};
    Message a = model_step(m, q);
    assert(a.kind == CALL && !strcmp(a.text, files[0]));
    a = model_step(m, (Message){RESULT, "值\\\n\""});
    assert(a.kind == CALL && !strcmp(a.text, files[1]) && turn == 1);
    response = "{\"usage\":{\"prompt_tokens\":21,\"prompt_cache_hit_tokens\":0,\"prompt_cache_miss_tokens\":21},\"choices\":[{\"finish_reason\":\"stop\",\"message\":{"
               "\"role\":\"assistant\",\"content\":\"完成\"}}]}";
    a = model_step(m, (Message){TOOL_ERROR, "not found"});
    assert(a.kind == ANSWER && !strcmp(a.text, "完成") && turn == 2);
    const char *success = response;
    response = "{";
    assert(model_step(m, (Message){QUESTION, "失败的问题不应保留"}).kind == FAILURE);
    response = success;
    a = model_step(m, (Message){QUESTION, "追问"});
    assert(a.kind == ANSWER && turn == 4);
    model_close(m);

    response = "{\"choices\":[{\"finish_reason\":\"tool_calls\",\"message\":{"
        "\"role\":\"assistant\",\"tool_calls\":["
        "{\"id\":\"x\",\"type\":\"function\",\"function\":{\"name\":\"read_file\","
        "\"arguments\":\"{\\\"path\\\":\\\"outside\\\"}\"}}]}}]}";
    m = model_open(files, 2);
    assert(m && model_step(m, q).kind == FAILURE);
    model_close(m);
    /* A rejected lab read receives a tool error and the model can continue. */
    m = model_open(files, 2);
    assert(m);
    model_enable_command(m, 3, 1, 42);
    a = model_step(m, q);
    assert(a.kind == CALL && !*a.text && !model_is_command(m));
    response = batch;
    a = model_step(m, (Message){TOOL_ERROR, "listed path only"});
    assert(a.kind == CALL && !strcmp(a.text, files[0]));
    assert(strstr(sent, "listed path only") && strstr(sent, "已达到本阶段建议"));
    a = model_step(m, (Message){RESULT, "ok"});
    assert(a.kind == CALL && !strcmp(a.text, files[1]));
    response = success;
    last_request = 1;
    assert(model_step(m, (Message){RESULT, "ok"}).kind == ANSWER);
    assert(strstr(sent, "本阶段工具次数已用完"));
    last_request = 0;
    response = batch;
    model_enable_command(m, 1, 0, 42);
    assert(model_step(m, q).kind == CALL);
    last_request = 1;
    response = success;
    assert(model_step(m, (Message){RESULT, "ok"}).kind == ANSWER);
    assert(strstr(sent, "\"tool_call_id\":\"two\",\"content\":\"Not executed"));
    last_request = 0;
    model_close(m);
    response = "{\"choices\":[";
    m = model_open(files, 2);
    assert(m && model_step(m, q).kind == FAILURE);
    model_close(m);
    response = "{\"choices\":[{\"finish_reason\":\"tool_calls\",\"message\":{"
        "\"role\":\"assistant\",\"tool_calls\":["
        "{\"id\":\"cmd\",\"type\":\"function\",\"function\":{\"name\":\"run_command\","
        "\"arguments\":\"{\\\"command\\\":\\\"pwd\\\"}\"}}]}}]}";
    m = model_open(files, 2);
    assert(m && model_step(m, q).kind == FAILURE);
    model_close(m);
    m = model_open(files, 2);
    assert(m);
    model_enable_command(m, 12, 0, 120);
    a = model_step(m, q);
    assert(a.kind == CALL && model_is_command(m) && !strcmp(a.text, "pwd"));
    response = success;
    assert(model_step(m, (Message){RESULT, "ok"}).kind == ANSWER);
    model_close(m);

    m = model_open(files, 2);
    assert(m);
    model_enable_command(m, 12, 0, 120);
    response = "{\"choices\":[{\"finish_reason\":\"tool_calls\",\"message\":{"
        "\"role\":\"assistant\",\"tool_calls\":["
        "{\"id\":\"bad\",\"type\":\"function\",\"function\":{\"name\":\"run_command\","
        "\"arguments\":\"{\"}}]}}]}";
    a = model_step(m, q);
    assert(a.kind == CALL && model_is_command(m) && !*a.text);
    response = success;
    assert(model_step(m, (Message){TOOL_ERROR, "Not executed"}).kind == ANSWER);
    assert(strstr(sent, "\"tool_call_id\":\"bad\"") && strstr(sent, "run_command error: Not executed"));
    model_close(m);
    free(sent);
    assert(!unlink(profile));
    puts("model tests passed");
}
