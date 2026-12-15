#ifndef SEED_METRICS_H
#define SEED_METRICS_H
#include "json.h"
#include <stdint.h>

typedef struct {
    int enabled;
    unsigned request, turn, tools;
    size_t raw_bytes, visible_bytes;
    unsigned stale, compacted;
    const char *policy;
} Metrics;

uint64_t monotonic_us(void);
void metric_request(Metrics *m, const Json *reply, uint64_t elapsed, int connected);
void metric_tool(Metrics *m, int command, int success, size_t bytes);
#endif
