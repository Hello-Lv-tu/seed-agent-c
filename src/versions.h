#ifndef SEED_VERSIONS_H
#define SEED_VERSIONS_H

#include "metrics.h"

/* The lab supplies snapshots from inside the same sandbox as the tools. */
typedef struct Versions Versions;
typedef const char *(*Snapshot)(void *state, const char *path);
Versions *versions_open(char **files, int count, Snapshot read, void *state, const char *policy);
void versions_read(Versions *v, const char *path, const char *text);
void versions_close(Versions *v);
int versions_refresh(Versions *v, FILE *history, int boundary);
int versions_record(Versions *v, long start, long end, const char *path, int argument);
int versions_write(Versions *v, Metrics *stats, FILE *out, const char *raw, size_t length);
#endif
