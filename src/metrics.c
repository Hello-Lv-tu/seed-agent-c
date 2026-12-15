#include "metrics.h"
#include <inttypes.h>
#include <string.h>
#include <time.h>

uint64_t monotonic_us(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000 + t.tv_nsec / 1000;
}

/* Never interpolate free-form server text, file paths or prompt content. */
static void count(const char *name, const Json *v)
{
    fprintf(stderr, ",\"%s\":", name);
    if (v && v->len < 20 && strspn(v->raw, "0123456789") == v->len)
        fwrite(v->raw, 1, v->len, stderr);
    else
        fputs("null", stderr);
}

void metric_request(Metrics *m, const Json *reply, uint64_t elapsed, int connected)
{
    ++m->request;
    Json *usage = field(reply, "usage");
    Json *total = field(usage, "total_tokens");
    if (!m->enabled) {
        if (total && total->len < 20 && strspn(total->raw, "0123456789") == total->len)
            fprintf(stderr, "[请求 %u] %.*s tokens\n", m->request, (int)total->len, total->raw);
        return;
    }
    Json *hit = field(usage, "prompt_cache_hit_tokens");
    if (!hit) hit = field(field(usage, "prompt_tokens_details"), "cached_tokens");
    fprintf(stderr, "{\"event\":\"request\",\"policy\":\"%s\",\"turn\":%u,"
            "\"request\":%u,\"elapsed_us\":%" PRIu64 ",\"response\":\"%s\","
            "\"raw_bytes\":%zu,\"visible_bytes\":%zu,\"stale\":%u,\"compacted\":%u",
            m->policy, m->turn, m->request, elapsed,
            reply ? "json" : connected ? "invalid" : "transport_error",
            m->raw_bytes, m->visible_bytes, m->stale, m->compacted);
    count("prompt", field(usage, "prompt_tokens"));
    count("completion", field(usage, "completion_tokens"));
    count("total", total);
    count("hit", hit);
    count("miss", field(usage, "prompt_cache_miss_tokens"));
    fputs("}\n", stderr);
}

void metric_tool(Metrics *m, int command, int success, size_t bytes)
{
    if (!m->enabled) return;
    fprintf(stderr, "{\"event\":\"tool\",\"turn\":%u,\"request\":%u,"
            "\"index\":%u,\"name\":\"%s\",\"ok\":%s,\"bytes\":%zu}\n",
            m->turn, m->request, ++m->tools, command ? "run_command" : "read_file", success ? "true" : "false", bytes);
}
