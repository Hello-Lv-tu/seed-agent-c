#include "versions.h"
#include <openssl/sha.h>
#include <stdlib.h>
#include <string.h>

/* Ranges cover only escaped string payloads, never message IDs or delimiters.
 * File payloads depend on one path. Opaque shell commands and their outputs
 * conservatively depend on the entire watched set. */
typedef struct Span {
    size_t start, end;
    const char *path;
    int argument, stale, hidden;
    struct Span *next;
} Span;

typedef struct {
    char *text;
    unsigned edits;
    int visible;
} Base;

struct Versions {
    Base *base;
    char **files;
    int count, initialized, flush, capacity;
    unsigned char (*digest)[SHA256_DIGEST_LENGTH];
    Snapshot read;
    void *state;
    Span *head, **tail;
    size_t pending, threshold, saved;
};

Versions *versions_open(char **files, int count, Snapshot read, void *state, const char *policy)
{
    if (!read || count <= 0) return NULL;
    Versions *v = calloc(1, sizeof *v);
    if (!v) return NULL;
    v->files = files;
    v->count = count;
    v->read = read;
    v->state = state;
    v->tail = &v->head;
    v->capacity = !strcmp(policy, "state");
    v->threshold = v->capacity ? 3 * 1024 * 1024 : 4096;
    const char *setting = getenv("SEED_RECENT_BYTES");
    if (setting) {
        if (!*setting || setting[strspn(setting, "0123456789")] ||
            !(v->threshold = strtoul(setting, NULL, 10)) || v->threshold > 4194304) {
            free(v);
            return NULL;
        }
    }
    v->digest = calloc((size_t)count, sizeof *v->digest);
    if (!v->digest) { free(v); return NULL; }
    if (!strcmp(policy, "delta")) {
        v->base = calloc((size_t)count, sizeof *v->base);
        if (!v->base) { versions_close(v); return NULL; }
    }
    return v;
}

void versions_close(Versions *v)
{
    if (!v) return;
    while (v->head) {
        Span *s = v->head;
        v->head = s->next;
        free(s);
    }
    if (v->base)
        for (int i = 0; i < v->count; ++i) free(v->base[i].text);
    free(v->base);
    free(v->digest);
    free(v);
}

static void retire(Versions *v, Span *s)
{
    if (s->stale) return;
    s->stale = 1;
    v->pending += s->end - s->start;
}

int versions_record(Versions *v, long start, long end, const char *path, int argument)
{
    if (!v || v->base || start == end) return 1;
    if (start < 0 || end < start) return 0;
    Span *s = calloc(1, sizeof *s);
    if (!s) return 0;
    s->start = (size_t)start;
    s->end = (size_t)end;
    s->path = path;
    s->argument = argument;
    if (path)
        for (Span *old = v->head; old; old = old->next)
            if (old->path && !strcmp(old->path, path)) retire(v, old);
    *v->tail = s;
    v->tail = &s->next;
    return 1;
}

void versions_read(Versions *v, const char *path, const char *text)
{
    if (!v || !v->base) return;
    for (int i = 0; i < v->count; ++i) {
        Base *b = &v->base[i];
        if (!strcmp(path, v->files[i])) {
            b->visible = b->text && !strcmp(b->text, text);
            b->edits = 0;
        }
    }
}

/* One contiguous line replacement preserves UTF-8 and exact line endings.
 * A model must have already seen the base. Re-anchor after three patches. */
static int delta_update(Base *b, FILE *h, const char *path, const char *text, int initial)
{
    char *copy = strdup(text);
    if (!copy) return 0;
    if (!initial) {
        const char *old = b->text;
        size_t m = strlen(old), n = strlen(copy), prefix = 0, suffix = 0;
        unsigned line = 1, drop = 0;
        for (size_t i = 0; i < m && i < n && old[i] == copy[i]; ++i)
            if (old[i] == '\n') { prefix = i + 1; ++line; }
        while (suffix < m - prefix && suffix < n - prefix &&
               old[m - suffix - 1] == copy[n - suffix - 1]) ++suffix;
        while (suffix && ((suffix < m && old[m - suffix - 1] != '\n') ||
                          (suffix < n && copy[n - suffix - 1] != '\n')))
            --suffix;
        int patch = b->visible && b->edits < 3 && prefix + suffix > 100 &&
                    !strstr(copy, "[变更结束]");
        fputs("\\n[变更，旧测试需复验] ", h);
        quote_inner(h, path);
        if (patch) {
            for (size_t i = prefix; i < m - suffix; ++i)
                if (old[i] == '\n' || i + 1 == m - suffix) ++drop;
            fprintf(h, " 从第%u行起删除%u行，原位插入以下文本（至结束标记）\\n", line, drop);
            char saved = copy[n - suffix];
            copy[n - suffix] = 0;
            quote_inner(h, copy + prefix);
            copy[n - suffix] = saved;
            fputs("[变更结束]", h);
            ++b->edits;
        } else {
            fputs(" 当前全文\\n", h);
            quote_inner(h, text);
            b->edits = 0;
        }
        b->visible = 1;
    }
    free(b->text);
    b->text = copy;
    return 1;
}

/* Called inside a JSON content string. Capture the initial hashes without
 * sending unread files. Later changes carry the real post-command content. */
int versions_refresh(Versions *v, FILE *h, int boundary)
{
    if (!v) return 1;
    int changed = 0;
    for (int i = 0; i < v->count; ++i) {
        const char *path = v->files[i];
        const char *text = v->read(v->state, path);
        unsigned char hash[SHA256_DIGEST_LENGTH];
        if (!text || !SHA256((const unsigned char *)text, strlen(text), hash)) return 0;
        int same = !memcmp(v->digest[i], hash, sizeof hash);
        memcpy(v->digest[i], hash, sizeof hash);
        if (v->base) {
            if ((!v->initialized || !same) &&
                !delta_update(&v->base[i], h, path, text, !v->initialized)) return 0;
            continue;
        }
        if (!v->initialized || same) continue;
        for (Span *s = v->head; s; s = s->next)
            if (!s->path || !strcmp(s->path, path)) retire(v, s);
        if (!changed++) {
            if (v->capacity) fputs("\\n[变更，只有依赖下列文件的旧测试需复验。文件数据]", h);
            else fputs("\\n[文件已变更。先前命令、测试和笔记仅作历史参考，需复验。以下是文件数据。]", h);
        }
        fputs("\\n", h);
        long start = ftell(h);
        quote_inner(h, path);
        fputs("\\n", h);
        quote_inner(h, text);
        if (!versions_record(v, start, ftell(h), path, 0)) return 0;
    }
    v->initialized = 1;
    if (boundary && v->pending) v->flush = 1;
    return !ferror(h);
}

int versions_write(Versions *v, Metrics *stats, FILE *out, const char *raw, size_t length)
{
    /* State preserves the sent prefix until the visible history reaches the watermark. */
    int pressure = length >= v->saved && length - v->saved >= v->threshold;
    if (v->capacity ? pressure : (v->flush || v->pending >= v->threshold)) {
        for (Span *s = v->head; s; s = s->next)
            if (s->stale) s->hidden = 1;
        v->pending = 0;
        v->flush = 0;
    }
    size_t pos = 0;
    stats->raw_bytes = stats->visible_bytes = length;
    stats->stale = stats->compacted = 0;
    for (Span *s = v->head; s; s = s->next) {
        if (!s->stale) continue;
        ++stats->stale;
        if (!s->hidden) continue;
        if (s->start < pos || s->end > length) return 0;
        const char *replacement = s->argument ? "{\\\"command\\\":\\\"# archived\\\"}" :
                                  s->path ? "[已更新]" : "[旧输出已归档]";
        if (v->capacity && s->end - s->start <= strlen(replacement)) continue;
        fwrite(raw + pos, 1, s->start - pos, out);
        fputs(replacement, out);
        stats->visible_bytes -= s->end - s->start;
        stats->visible_bytes += strlen(replacement);
        pos = s->end;
        ++stats->compacted;
    }
    if (v->capacity) v->saved = length - stats->visible_bytes;
    fwrite(raw + pos, 1, length - pos, out);
    return !ferror(out);
}
