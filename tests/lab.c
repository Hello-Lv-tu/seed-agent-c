/* Opt-in experiment runner, never linked into the desktop application. */
#include "model.h"
#include "metrics.h"
#include <inttypes.h>
#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

typedef struct {
    Model *m;
    const char *root;
    char output[65536], snapshot[65536];
    unsigned errors, actions, brief;
    int journal, count, views;
    char **files;
} Lab;

static Message step(void *ptr, Message input)
{
    Lab *lab = ptr;
    return model_step(lab->m, input);
}

/* Excerpt the captured bytes before they enter the conversation. Raw data
 * stays in the per-run read-only journal, outside the candidate's work tree. */
static size_t boundary(const char *s, size_t n)
{
    while (n && ((unsigned char)s[n] & 0xc0) == 0x80) --n;
    return n;
}

static Message excerpt(Lab *lab, char *raw, size_t used, int code, int truncated, OutputView view)
{
    char path[512];
    int n = snprintf(path, sizeof path, "%s/notes/output-%u.txt", lab->root, lab->actions);
    if (n < 0 || (size_t)n >= sizeof path) return (Message){TOOL_ERROR, "journal path too long"};
    FILE *log = fopen(path, "wx");
    if (!log) return (Message){TOOL_ERROR, "cannot create output journal"};
    size_t saved = fwrite(raw, 1, used, log);
    if (fclose(log) || saved != used) return (Message){TOOL_ERROR, "cannot save output journal"};

    char *out = lab->output;
    if (view != VIEW_AUTO) {
        const char *start = raw;
        const char *selection = view == VIEW_STATUS ? "status" : "full";
        if (view == VIEW_STATUS) start = raw + used;
        if (view == VIEW_TAIL || view == VIEW_FAILURES) {
            const char *failure = strstr(raw, "\n======================================================================\n");
            if (view == VIEW_FAILURES && failure) {
                start = failure + 1;
                selection = "failures";
            } else {
                selection = view == VIEW_FAILURES ? "tail_no_unittest_separator" : "tail";
                unsigned lines = 0;
                start = raw + used;
                while (start > raw) {
                    if (start[-1] == '\n' && start != raw + used && ++lines == 12) break;
                    --start;
                }
            }
        }
        if (raw + used - start > 65000)
            start = raw + boundary(raw, used - 65000);
        size_t omitted = (size_t)(start - raw);
        snprintf(out, sizeof lab->output,
                 "[exit=%d selection=%s captured_bytes=%zu omitted_prefix_bytes=%zu truncated=%d log=/journal/output-%u.txt]\n%s",
                 code, selection, used, omitted, truncated, lab->actions, start);
        fprintf(stderr, "{\"event\":\"selection\",\"saved\":%zu,\"omitted\":%zu,\"returned\":%zu}\n",
                used, omitted, strlen(out));
        return (Message){RESULT, out};
    }
    size_t pos = (size_t)snprintf(out, sizeof lab->output,
        "[excerpt, %zu bytes saved%s, use grep or sed -n for specific lines: /journal/output-%u.txt]\n",
        used, truncated ? ", TRUNCATED at capture limit" : "", lab->actions);
    size_t head = boundary(raw, 160);
    memcpy(out + pos, raw, head);
    pos += head;
    out[pos++] = '\n';
    unsigned line = 0, shown = 0;
    for (char *p = raw; *p && shown < 4; ) {
        char *end = strchr(p, '\n');
        if (end) *end = 0;
        ++line;
        if (strstr(p, "error:") || strstr(p, "Error:") || strstr(p, "FAIL") ||
            strstr(p, "ERROR") || strstr(p, "undefined reference") ||
            strstr(p, "not found") || strstr(p, "失败") || strstr(p, "错误")) {
            size_t len = strlen(p);
            pos += (size_t)snprintf(out + pos, sizeof lab->output - pos, "[L%u] %.*s\n",
                                   line, (int)boundary(p, len > 240 ? 240 : len), p);
            ++shown;
        }
        if (!end) break;
        *end = '\n';
        p = end + 1;
    }
    size_t tail = boundary(raw, used - 384);
    snprintf(out + pos, sizeof lab->output - pos, "[...]\n%s\nexit=%d", raw + tail, code);
    fprintf(stderr, "{\"event\":\"excerpt\",\"saved\":%zu,\"returned\":%zu,\"matches\":%u}\n",
            used, strlen(out), shown);
    return (Message){RESULT, out};
}

static Message invoke(Lab *lab, Message call, int snapshot)
{
    int command = !snapshot && model_is_command(lab->m);
    static char capture[1024 * 1024 + 1];
    /* A deliberate range read should never generate a second excerpt. */
    int lookup = command && lab->brief && strstr(call.text, "/journal/");
    int brief = command && lab->brief && !lookup;
    char *output = brief ? capture : snapshot ? lab->snapshot : lab->output;
    size_t cap = brief ? sizeof capture - 1 : sizeof lab->output - 64;
    if (command && !*call.text) {
        fputs("{\"event\":\"invalid_command\"}\n", stderr);
        return (Message){TOOL_ERROR, "Not executed. Use one JSON field named command, a nonempty Bash string up to 65536 bytes. Check escaping or split the edit."};
    }
    if (!command && !*call.text) {
        fputs("{\"event\":\"invalid_read\"}\n", stderr);
        return (Message){TOOL_ERROR, "read_file requires the exact listed path. Check the schema."};
    }
    if (!snapshot) ++lab->actions;
    int pipefd[2];
    if (pipe(pipefd)) return (Message){TOOL_ERROR, "pipe failed"};
    pid_t child = fork();
    if (child == 0) {
        close(pipefd[0]);
        if (dup2(pipefd[1], STDOUT_FILENO) < 0 || dup2(pipefd[1], STDERR_FILENO) < 0)
            _exit(126);
        close(pipefd[1]);
        execl("/bin/bash", "bash", "tests/sandbox.sh", lab->root,
              snapshot ? "snapshot" : command ? "run" : "read", call.text, (char *)NULL);
        _exit(127);
    }
    close(pipefd[1]);
    if (child < 0) {
        close(pipefd[0]);
        return (Message){TOOL_ERROR, "fork failed"};
    }
    size_t used = 0;
    char chunk[4096];
    int truncated = 0, status = 0, failed = 0;
    for (;;) {
        ssize_t n = read(pipefd[0], chunk, sizeof chunk);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) { failed = n < 0; break; }
        size_t available = cap - used;
        size_t take = (size_t)n < available ? (size_t)n : available;
        if (take < (size_t)n && !truncated) {
            truncated = 1;
            output[cap] = chunk[take];
        }
        memcpy(output + used, chunk, take);
        used += take;
    }
    close(pipefd[0]);
    while (waitpid(child, &status, 0) < 0)
        if (errno != EINTR) return (Message){TOOL_ERROR, "waitpid failed"};
    if (failed || memchr(output, 0, used)) return (Message){TOOL_ERROR, "invalid text"};
    if (truncated && (brief || lookup)) used = boundary(output, used);
    output[used] = 0;
    int code = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
    if (snapshot) {
        if (code || truncated) return (Message){TOOL_ERROR, "snapshot failed"};
        return (Message){RESULT, output};
    }
    if (lab->journal && (code || truncated)) {
        char path[512];
        snprintf(path, sizeof path, "%s/notes/error-%u.txt", lab->root, ++lab->errors);
        FILE *log = fopen(path, "wx");
        if (!log) {
            perror("error note");
            return (Message){TOOL_ERROR, "cannot create error note"};
        }
        fprintf(log, "tool=%u exit=%d truncated=%d\n", lab->actions, code, truncated);
        fwrite(output + (used > 2048 ? used - 2048 : 0), 1, used > 2048 ? 2048 : used, log);
        fclose(log);
        fprintf(stderr, "{\"event\":\"error_note\",\"id\":%u}\n", lab->errors);
    }
    if (!command) {
        if (truncated) return (Message){TOOL_ERROR, "text too large"};
        return (Message){code ? TOOL_ERROR : RESULT, output};
    }
    fprintf(stderr, "{\"event\":\"command_exit\",\"code\":%d,\"truncated\":%s}\n",
            code, truncated ? "true" : "false");
    if (lookup) fputs("{\"event\":\"journal_reference\"}\n", stderr);
    OutputView view = model_view(lab->m);
    if (lab->views)
        fprintf(stderr, "{\"event\":\"view\",\"id\":%d,\"lookup\":%d}\n", (int)view, lookup);
    if (brief && ((view == VIEW_AUTO && used > lab->brief) ||
                  (view == VIEW_FULL && used > 65472) || view >= VIEW_FAILURES))
        return excerpt(lab, output, used, code, truncated, view);
    snprintf(output + used, sizeof lab->output - used, "%s\nexit=%d",
             truncated ? "\n[truncated]" : "", code);
    return (Message){RESULT, output};
}

static const char *snapshot(void *ptr, const char *path)
{
    Message a = invoke(ptr, (Message){CALL, path}, 1);
    return a.kind == RESULT ? a.text : NULL;
}

static Message execute(void *ptr, Message call)
{
    Lab *lab = ptr;
    uint64_t start = monotonic_us();
    Message result = invoke(ptr, call, 0);
    if (model_metrics(lab->m)) {
        int file = -1, compile = 0, edit = 0;
        if (model_is_command(lab->m)) {
            if (strstr(call.text, "/task/query.py"))
                fprintf(stderr, "{\"event\":\"query_ref\",\"status\":%d}\n",
                        strstr(call.text, "--status") != NULL);
            if (strstr(call.text, "/task/check.py"))
                fprintf(stderr, "{\"event\":\"suite_ref\",\"expanded\":%d}\n",
                        strstr(call.text, "--full") != NULL);
            compile = strstr(call.text, "gcc ") || strstr(call.text, "clang ");
            edit = strstr(call.text, "sed -i") || strstr(call.text, "python") ||
                   strstr(call.text, "patch ") || (strchr(call.text, '>') && strstr(call.text, ".h"));
        } else {
            for (int i = 0; i < lab->count; i++)
                if (!strcmp(lab->files[i], call.text)) file = i;
        }
        fprintf(stderr, "{\"event\":\"tool_time\",\"elapsed_us\":%" PRIu64
                ",\"file\":%d,\"compile\":%d,\"edit_hint\":%d}\n",
                monotonic_us() - start, file, compile, edit);
    }
    return result;
}

static unsigned setting(const char *name, unsigned fallback)
{
    const char *s = getenv(name);
    if (!s) return fallback;
    if (!*s || strlen(s) > 6 || s[strspn(s, "0123456789")]) {
        fprintf(stderr, "%s must be 0..999999\n", name);
        exit(2);
    }
    return (unsigned)atoi(s);
}

int main(int argc, char **argv)
{
    if (argc < 3) return 2;
    signal(SIGPIPE, SIG_IGN);
    unsigned limit = setting("SEED_LAB_LIMIT", 12);
    unsigned warn = setting("SEED_LAB_WARN", 0);
    unsigned timeout_s = setting("SEED_HTTP_TIMEOUT", 120);
    if (!timeout_s) {
        fputs("SEED_HTTP_TIMEOUT must be positive\n", stderr);
        return 2;
    }
    if (!limit) limit = UINT_MAX;
    unsigned brief = setting("SEED_LAB_BRIEF", 0);
    if (brief && (brief < 2048 || brief > 65472)) {
        fputs("SEED_LAB_BRIEF must be 0 or 2048..65472 bytes\n", stderr);
        return 2;
    }
    unsigned views = setting("SEED_LAB_VIEWS", 0);
    if (views > 1 || (views && !brief)) {
        fputs("SEED_LAB_VIEWS=1 requires SEED_LAB_BRIEF\n", stderr);
        return 2;
    }
    Lab lab = {.views = (int)views, .brief = brief, .root = argv[1],
               .count = argc - 2, .files = argv + 2, .m = model_open(argv + 2, argc - 2)};
    if (!lab.m) return 1;
    lab.journal = getenv("SEED_LAB_JOURNAL") != NULL;
    model_enable_command(lab.m, limit, warn, timeout_s);
    if (views) model_enable_views(lab.m);
    if (!model_watch(lab.m, snapshot, &lab)) {
        fputs("invalid file tracking configuration\n", stderr);
        model_close(lab.m);
        return 2;
    }
    char *task = NULL;
    size_t len = 0;
    int status = 0;
    while (getline(&task, &len, stdin) >= 0) {
        if (!strncmp(task, "@focus ", 7)) {
            size_t digits = strspn(task + 7, "0123456789");
            if (!digits || digits > 6 || strcmp(task + 7 + digits, "\n") ||
                !model_focus(lab.m, (unsigned)atoi(task + 7))) {
                fputs("invalid focus directive\n", stderr);
                status = 1;
                break;
            }
            continue;
        }
        if (lab.journal && !strcmp(task, "@verified\n")) {
            int compacted = model_verified(lab.m);
            fprintf(stderr, "{\"event\":\"verified\",\"compacted\":%d}\n", compacted);
            continue;
        }
        Message a = run_loop(task, step, execute, &lab, limit);
        if (a.kind != ANSWER) {
            fprintf(stderr, "lab error: %s\n", a.text);
            status = 1;
            break;
        }
        if (lab.journal) {
            char path[512];
            snprintf(path, sizeof path, "%s/pending", lab.root);
            FILE *out = fopen(path, "wx");
            if (!out) { status = 1; break; }
            fprintf(out, "%s\n", a.text);
            if (fclose(out)) { status = 1; break; }
            puts(!strncmp(a.text, "SOLVED\n", 7) && a.text[7] ? "solved" : "open");
        } else puts("completed");
        fflush(stdout);
    }
    free(task);
    model_close(lab.m);
    return status;
}
