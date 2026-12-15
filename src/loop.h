#ifndef SEED_LOOP_H
#define SEED_LOOP_H

typedef enum {
    QUESTION, CALL, RESULT, TOOL_ERROR, ANSWER, FAILURE
} Kind;

/* Text belongs to the caller or callback and must outlive the next step. */
typedef struct {
    Kind kind;
    const char *text;
} Message;

typedef Message (*Step)(void *state, Message input);

Message run_loop(const char *question, Step decide, Step tool, void *state,
                 unsigned max_calls);

#endif
