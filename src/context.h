#ifndef SEED_CONTEXT_H
#define SEED_CONTEXT_H
#include "metrics.h"

/* Offsets refer to the original serialized history. Only the outgoing view changes. */
typedef struct Batch Batch;
typedef struct Observation Observation;
typedef struct {
    Batch *batches;
    Observation *pending;
    size_t budget, recent, user_end;
    int track_changes;
    int notebook, tiered, focused;
    unsigned topic;
} Context;

int context_init(Context *c, Metrics *stats);
int context_verified(Context *c, long end);
void context_clear(Context *c);
int context_begin(Context *c, long user_end);
int context_observe(Context *c, const char *path, const char *text, int ok);
int context_commit(Context *c, long answer_start, long end);
int context_write(Context *c, Metrics *stats, FILE *out, const char *raw, size_t length);
#endif
