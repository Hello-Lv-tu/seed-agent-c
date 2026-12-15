#include "loop.h"

Message run_loop(const char *question, Step decide, Step tool, void *state,
                 unsigned max_calls)
{
    Message input = {QUESTION, question};
    for (;;) {
        Message action = decide(state, input);
        if (action.kind == ANSWER || action.kind == FAILURE)
            return action;
        if (action.kind != CALL)
            return (Message){FAILURE, "决策返回了未知动作"};
        if (max_calls == 0)
            return (Message){FAILURE, "已达到工具调用上限"};
        --max_calls;
        input = tool(state, action);
        if (input.kind != RESULT && input.kind != TOOL_ERROR)
            return (Message){FAILURE, "工具返回了无效结果"};
    }
}
