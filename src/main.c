#include "loop.h"
#include "model.h"
#include <signal.h>

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { MAX_BYTES = 64 * 1024 };

typedef struct {
    Model *model;
    char document[MAX_BYTES + 1];
    char *command;
    char *path;
    unsigned first, last;
    size_t capacity;
} Session;

static Message read_file(void *state, Message call)
{
    Session *session = state;
    if (!session->model || !model_metrics(session->model)) fprintf(stderr, "[读取] %s\n", call.text);
    int fd = open(call.text, O_RDONLY | O_NONBLOCK | O_NOFOLLOW);
    if (fd < 0)
        return (Message){TOOL_ERROR, strerror(errno)};

    struct stat info;
    Message result = {RESULT, session->document};
    size_t used = 0;
    if (fstat(fd, &info) < 0) {
        result = (Message){TOOL_ERROR, strerror(errno)};
    } else if (!S_ISREG(info.st_mode)) {
        result = (Message){TOOL_ERROR, "需要普通文件"};
    } else {
        while (used < sizeof session->document) {
            ssize_t n = read(fd, session->document + used, sizeof session->document - used);
            if (n == 0)
                break;
            if (n < 0) {
                if (errno == EINTR)
                    continue;
                result = (Message){TOOL_ERROR, strerror(errno)};
                break;
            }
            used += (size_t)n;
        }
    }
    close(fd);
    if (result.kind == TOOL_ERROR)
        return result;
    if (used > MAX_BYTES)
        return (Message){TOOL_ERROR, "文件超过 64 KiB"};
    if (memchr(session->document, 0, used) || memchr(session->document, 27, used))
        return (Message){TOOL_ERROR, "文件含 NUL 或 ESC 控制字符"};
    session->document[used] = 0;
    return result;
}

static int number(const char **p, unsigned *value)
{
    if (**p < '0' || **p > '9')
        return 0;
    char *end;
    errno = 0;
    unsigned long n = strtoul(*p, &end, 10);
    if (errno || n == 0 || n > UINT_MAX)
        return 0;
    *value = (unsigned)n;
    *p = end;
    return 1;
}

/* Only quote bytes from the most recent successful tool result. */
static Message cite(Session *session, const char *range)
{
    unsigned first, last;
    if (!number(&range, &first) || *range++ != ' ' ||
        !number(&range, &last) || *range || first > last)
        return (Message){FAILURE, "需要有效的起止行号"};
    char *line = session->document, *start = NULL;
    for (unsigned n = 1; *line; ++n) {
        if (n == first)
            start = line;
        char *end = strchr(line, '\n');
        if (n == last) {
            if (end) {
                if (end > line && end[-1] == '\r')
                    --end;
                *end = 0;
            }
            session->first = first;
            session->last = last;
            return (Message){ANSWER, start};
        }
        if (!end)
            break;
        line = end + 1;
    }
    return (Message){FAILURE, "引用超出文件范围"};
}

static Message manual(void *state, Message input)
{
    Session *s = state;
    if (input.kind == RESULT) {
        const char *line = input.text;
        for (unsigned n = 1; *line; ++n) {
            size_t len = strcspn(line, "\n");
            fprintf(stderr, "%u | %.*s\n", n, (int)len, line);
            line += len;
            if (*line)
                ++line;
        }
    } else {
        fprintf(stderr, "[%s] %s\n", input.kind == QUESTION ? "任务" : "读取失败", input.text);
    }
    if (isatty(STDIN_FILENO))
        fputs("read 文件路径 | cite 起行 末行 | answer 答复 | fail 原因\n> ", stderr);

    ssize_t len = getline(&s->command, &s->capacity, stdin);
    if (len < 0)
        return (Message){FAILURE, ferror(stdin) ? "读取动作失败" : "输入结束，尚无回答"};
    char *cmd = s->command;
    if (memchr(cmd, 0, (size_t)len))
        return (Message){FAILURE, "动作含 NUL"};
    while (len && (cmd[len - 1] == '\n' || cmd[len - 1] == '\r'))
        cmd[--len] = 0;
    char *arg = strchr(cmd, ' ');
    if (!arg || !arg[1])
        return (Message){FAILURE, "动作需要参数"};
    *arg++ = 0;
    if (!strcmp(cmd, "read")) {
        char *path = strdup(arg);
        if (!path)
            return (Message){FAILURE, "内存不足"};
        free(s->path);
        s->path = path;
        return (Message){CALL, path};
    }
    if (!strcmp(cmd, "cite")) {
        if (input.kind != RESULT)
            return (Message){FAILURE, "没有可引用的读取结果"};
        return cite(s, arg);
    }
    if (!strcmp(cmd, "answer"))
        return (Message){ANSWER, arg};
    if (!strcmp(cmd, "fail"))
        return (Message){FAILURE, arg};
    return (Message){FAILURE, "未知动作"};
}

static Message decide(void *state, Message input)
{
    Session *s = state;
    return model_step(s->model, input);
}

static int chat(Session *s, char **files, int count, unsigned limit)
{
    char *line = NULL;
    size_t size = 0;
    int tty = isatty(STDIN_FILENO);
    if (tty) {
        puts("\n  Seed Agent C    ·    在线对话");
        puts("  /new 新对话    /exit 退出    关闭后不保留聊天记录");
        puts("  发送问题会调用模型。请勿输入密钥或隐私信息。\n");
    }
    for (;;) {
        if (tty) {
            fputs("你 › ", stdout);
            fflush(stdout);
        }
        ssize_t len = getline(&line, &size, stdin);
        if (len < 0) break;
        while (len && (line[len - 1] == '\n' || line[len - 1] == '\r'))
            line[--len] = 0;
        if (strspn(line, " \t") == (size_t)len) continue;
        if (!strcmp(line, "/exit")) break;
        if (!strcmp(line, "/new")) {
            model_close(s->model);
            s->model = model_open(files, count);
            if (!s->model) { free(line); return 1; }
            if (tty) puts("已开始新对话。\n");
            continue;
        }
        if (tty) fputs("正在思考…\n", stderr);
        Message reply = run_loop(line, decide, read_file, s, limit);
        if (reply.kind == FAILURE)
            fprintf(stderr, "本轮失败，未加入对话。%s\n", reply.text);
        else
            printf(tty ? "\nSeed › %s\n\n" : "%s\n", reply.text);
        fflush(stdout);
    }
    free(line);
    return ferror(stdin) ? 1 : 0;
}

int main(int argc, char **argv)
{
    unsigned limit = 8;
    int option;
    while ((option = getopt(argc, argv, "+n:")) != -1) {
        const char *arg = optarg;
        if (option != 'n' || !number(&arg, &limit) || *arg)
            goto usage;
    }
    if (optind == argc) goto usage;
    const char *mode = argv[optind++];
    int interactive = !strcmp(mode, "chat");
    int online = interactive || !strcmp(mode, "ask");
    if (!online && (strcmp(mode, "manual") || argc - optind != 1))
        goto usage;
    if (!interactive && (optind == argc || !*argv[optind])) goto usage;
    const char *question = interactive ? NULL : argv[optind++];
    char **files = argv + optind;
    int count = argc - optind;
    Session session = {0};
    if (online) {
        signal(SIGPIPE, SIG_IGN);
        session.model = model_open(files, count);
        if (!session.model) return 1;
    }
    int status;
    if (interactive) {
        status = chat(&session, files, count, limit);
    } else {
        Message reply = run_loop(question, online ? decide : manual, read_file, &session, limit);
        if (session.first)
            printf("%s:%u-%u\n", session.path, session.first, session.last);
        fprintf(reply.kind == ANSWER ? stdout : stderr, "%s\n", reply.text);
        status = reply.kind == ANSWER ? 0 : 1;
    }
    free(session.path);
    free(session.command);
    model_close(session.model);
    return status;
usage:
    fprintf(stderr, "用法：%s [-n 工具调用上限] chat [文件...] | ask '任务' [文件...] | manual '任务'\n", argv[0]);
    return 2;
}
