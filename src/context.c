#include "context.h"
#include <errno.h>
#include <openssl/sha.h>
#include <stdlib.h>
#include <string.h>

struct Observation {
    const char *path;  /* from the persistent file list */
    unsigned char digest[SHA256_DIGEST_LENGTH];
    int ok;
    Observation *next;
};

/* A multi-tool assistant turn and all of its replies must stay together. */
struct Batch {
    size_t start, answer, end;
    int compact, stale;
    unsigned topic;
    Observation *reads;
    Batch *next;
};

static void discard(Observation *p)
{
    while (p) {
        Observation *next = p->next;
        free(p);
        p = next;
    }
}

void context_clear(Context *c)
{
    discard(c->pending);
    while (c->batches) {
        Batch *b = c->batches;
        c->batches = b->next;
        discard(b->reads);
        free(b);
    }
    *c = (Context){0};
}

int context_init(Context *c, Metrics *stats)
{
    const char *policy = getenv("SEED_CONTEXT");
    stats->policy = "linear";
    if (!policy || !strcmp(policy, "linear")) return 1;
    if (!strcmp(policy, "delta") || !strcmp(policy, "tiered") || !strcmp(policy, "focus")) {
        c->tiered = !strcmp(policy, "tiered");
        c->focused = !strcmp(policy, "focus");
        stats->policy = c->tiered ? "tiered" : c->focused ? "focus" : "delta";
        return 1;
    }
    if (!strcmp(policy, "state")) {
        stats->policy = "state";
        return 1;
    }
    if (!strcmp(policy, "latest")) {
        stats->policy = "latest";
        return 1;
    }
    if (!strcmp(policy, "notebook")) {
        stats->policy = "notebook";
        c->notebook = 1;
        return 1;
    }
    if (!strcmp(policy, "evidence")) c->track_changes = 1;
    else if (strcmp(policy, "reset")) return 0;
    stats->policy = c->track_changes ? "evidence" : "reset";
    c->budget = 32 * 1024;
    const char *size = getenv("SEED_RECENT_BYTES");
    if (size) {
        if (!*size || size[strspn(size, "0123456789")]) return 0;
        errno = 0;
        c->budget = strtoul(size, NULL, 10);
        if (errno || !c->budget || c->budget > 4 * 1024 * 1024) return 0;
    }
    return 1;
}

int context_begin(Context *c, long user_end)
{
    discard(c->pending);
    c->pending = NULL;
    if (user_end < 0) return 0;
    c->user_end = (size_t)user_end;
    return 1;
}

int context_observe(Context *c, const char *path, const char *text, int ok)
{
    if (!c->track_changes) return 1;
    Observation *v = calloc(1, sizeof *v);
    if (!v) return 0;
    v->path = path;
    v->ok = ok;
    if (ok && !SHA256((const unsigned char *)text, strlen(text), v->digest)) {
        free(v);
        return 0;
    }
    v->next = c->pending;
    c->pending = v;
    return 1;
}

static int changed(const Batch *b, const Observation *reads)
{
    for (const Observation *old = b->reads; old; old = old->next) {
        for (const Observation *v = reads; v; v = v->next) {
            /* A failed read is not evidence that a file changed. */
            if (v->ok && !strcmp(old->path, v->path) &&
                (!old->ok || memcmp(old->digest, v->digest, sizeof v->digest)))
                return 1;
        }
    }
    return 0;
}

int context_commit(Context *c, long answer_start, long end)
{
    if (answer_start < 0 || end < answer_start || (size_t)answer_start < c->user_end)
        return 0;
    if ((!c->budget && !c->notebook && !c->tiered && !c->focused) || (size_t)answer_start == c->user_end) return 1;
    Batch *fresh = calloc(1, sizeof *fresh);
    if (!fresh) return 0;
    fresh->topic = c->topic;
    fresh->start = c->user_end;
    fresh->answer = (size_t)answer_start;
    fresh->end = (size_t)end;
    fresh->reads = c->pending;
    c->pending = NULL;

    Batch **link = &c->batches;
    while (*link) {
        Batch *b = *link;
        if (!b->stale && changed(b, fresh->reads)) {
            if (!b->compact) c->recent -= b->answer - b->start;
            b->stale = 1;
            discard(b->reads);
            b->reads = NULL;
        }
        link = &b->next;
    }
    *link = fresh;
    c->recent += fresh->answer - fresh->start;
    if (c->budget && c->recent >= c->budget) {
        for (Batch *b = c->batches; b; b = b->next) b->compact = 1;
        c->recent = 0;
    }
    return 1;
}

/* Called by a trusted evaluator after checking the latest submitted state.
 * Leave every unresolved round intact, even across a later passing round. */
int context_verified(Context *c, long end)
{
    if (!c->notebook || !c->batches || end <= 0) return 0;
    Batch *b = c->batches;
    while (b->next) b = b->next;
    if (b->end != (size_t)end || b->compact) return 0;
    b->compact = 1;
    c->recent -= b->answer - b->start;
    return 1;
}

int context_write(Context *c, Metrics *stats, FILE *out, const char *raw, size_t length)
{
    static const char superseded[] =
        ",{\"role\":\"assistant\",\"content\":\"[原文件已更新，本轮旧结论已撤回]\"}";
    stats->raw_bytes = stats->visible_bytes = length;
    stats->stale = stats->compacted = 0;
    size_t pos = 0;
    for (Batch *b = c->batches; b; b = b->next) {
        int stale = b->stale || changed(b, c->pending);
        /* Reversible views. Questions and final notes remain visible. */
        int cold = (c->tiered && b->next) || (c->focused && b->topic != c->topic);
        if (!stale && !b->compact && !cold) continue;
        if (b->start < pos || b->end > length) return 0;
        fwrite(raw + pos, 1, b->start - pos, out);
        if (stale) {
            ++stats->stale;
            fputs(superseded, out);
            stats->visible_bytes += sizeof superseded - 1;
            pos = b->end;
        } else {
            ++stats->compacted;
            pos = b->answer;
        }
        stats->visible_bytes -= pos - b->start;
    }
    fwrite(raw + pos, 1, length - pos, out);
    return !ferror(out);
}
