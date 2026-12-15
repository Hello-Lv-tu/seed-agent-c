#ifndef SEED_MODEL_H
#define SEED_MODEL_H

#include "loop.h"
#include "versions.h"

typedef struct Model Model;

Model *model_open(char **files, int count);
Message model_step(Model *m, Message input);
int model_focus(Model *m, unsigned topic);
int model_verified(Model *m);
int model_watch(Model *m, Snapshot read, void *state);
void model_enable_command(Model *m, unsigned limit, unsigned warn, unsigned timeout_s);
typedef enum { VIEW_AUTO, VIEW_FULL, VIEW_FAILURES, VIEW_TAIL, VIEW_STATUS } OutputView;
void model_enable_views(Model *m);
OutputView model_view(const Model *m);
int model_is_command(const Model *m);
int model_metrics(const Model *m);
void model_close(Model *m);

#endif
