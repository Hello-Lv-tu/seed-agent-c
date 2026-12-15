#include "http.h"
#include <errno.h>
#include <openssl/ssl.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <time.h>

enum { MAX_WIRE = 2 * 1024 * 1024 };

static char *unchunk(char *body)
{
    char *in = body, *out = body, *end = body + strlen(body);
    for (;;) {
        char *line = strstr(in, "\r\n"), *suffix;
        if (!line || !strspn(in, "0123456789abcdefABCDEF")) return NULL;
        errno = 0;
        unsigned long n = strtoul(in, &suffix, 16);
        if (errno || (suffix != line && *suffix != ';')) return NULL;
        in = line + 2;
        if (n == 0) {
            if (strncmp(in, "\r\n", 2) && !strstr(in, "\r\n\r\n")) return NULL;
            *out = 0;
            return body;
        }
        if (n > (size_t)(end - in) || strncmp(in + n, "\r\n", 2)) return NULL;
        memmove(out, in, n);
        out += n;
        in += n + 2;
    }
}

char *http_body(char *wire, int clean_close)
{
    int status;
    char *sep = strstr(wire, "\r\n\r\n");
    if (!sep || sscanf(wire, "HTTP/1.%*1[01] %3d", &status) != 1) return NULL;
    if (status != 200) {
        fprintf(stderr, "[HTTP] %d\n", status);
        return NULL;
    }
    char *body = sep + 4;
    size_t length = SIZE_MAX;
    int chunked = 0;
    for (char *p = strstr(wire, "\r\n") + 2; p < sep;) {
        char *end = strstr(p, "\r\n");
        *end = 0;
        char *value = strchr(p, ':');
        if (!value) return NULL;
        *value++ = 0;
        value += strspn(value, " \t");
        if (!strcasecmp(p, "Transfer-Encoding")) {
            if (chunked || strcasecmp(value, "chunked")) return NULL;
            chunked = 1;
        } else if (!strcasecmp(p, "Content-Length")) {
            if (length != SIZE_MAX || !*value || value[strspn(value, "0123456789")])
                return NULL;
            length = strtoul(value, NULL, 10);
            if (length > MAX_WIRE) return NULL;
        }
        p = end + 2;
    }
    if (chunked) return length == SIZE_MAX ? unchunk(body) : NULL;
    if (length == SIZE_MAX ? !clean_close : strlen(body) != length) return NULL;
    return body;
}

static long now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000L + t.tv_nsec / 1000000L;
}

static int wait_io(BIO *io, long deadline)
{
    int fd = BIO_get_fd(io, NULL);
    long left = deadline - now_ms();
    if (!BIO_should_retry(io) || fd < 0 || left <= 0) return 0;
    struct pollfd p = {fd, BIO_should_read(io) ? POLLIN : POLLOUT, 0};
    return poll(&p, 1, (int)left) > 0;
}

char *post_chat(const char *base, const char *key, const char *body, unsigned timeout_s)
{
    if (strncmp(base, "https://", 8) || strpbrk(base, " \t\r\n?#@") ||
        !*key || strpbrk(key, " \t\r\n")) return NULL;
    const char *authority = base + 8;
    size_t n = strcspn(authority, "/");
    if (!n || n > 260) return NULL;
    char host[261];
    memcpy(host, authority, n);
    host[n] = 0;
    char *port = strchr(host, ':');
    if (port) {
        *port++ = 0;
        if (!*port || port[strspn(port, "0123456789")] || strlen(port) > 5 ||
            atoi(port) <= 0 || atoi(port) > 65535) return NULL;
    } else port = "443";
    if (!*host || *host == '.' ||
        host[strspn(host, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-")])
        return NULL;
    const char *path = authority + n;
    size_t plen = strlen(path);
    if (plen && path[plen - 1] == '/') --plen;

    char *request = NULL, *wire = NULL, *answer = NULL;
    size_t size = 0;
    FILE *out = open_memstream(&request, &size);
    if (!out) return NULL;
    fprintf(out, "POST %.*s/chat/completions HTTP/1.1\r\nHost: %.*s\r\n"
            "Authorization: Bearer %s\r\nContent-Type: application/json\r\n"
            "Accept: application/json\r\nConnection: close\r\nContent-Length: %zu\r\n\r\n%s",
            (int)plen, path, (int)n, authority, key, strlen(body), body);
    int failed = ferror(out);
    if (fclose(out) || failed) { free(request); return NULL; }

    SSL_CTX *ctx = SSL_CTX_new(TLS_client_method());
    BIO *io = NULL;
    SSL *ssl = NULL;
    long deadline = now_ms() + timeout_s * 1000L;
    const char *stage = "初始化 TLS";
    if (!ctx || !SSL_CTX_set_default_verify_paths(ctx)) goto done;
    SSL_CTX_set_verify(ctx, SSL_VERIFY_PEER, NULL);
    io = BIO_new_ssl_connect(ctx);
    if (!io || BIO_get_ssl(io, &ssl) <= 0 || !ssl ||
        !SSL_set_tlsext_host_name(ssl, host) || !SSL_set1_host(ssl, host) ||
        !BIO_set_conn_hostname(io, host) || !BIO_set_conn_port(io, port) ||
        !BIO_set_nbio(io, 1)) goto done;

    stage = "连接或证书校验";
    while (BIO_do_connect(io) <= 0)
        if (!wait_io(io, deadline)) goto done;
    if (SSL_get_verify_result(ssl) != X509_V_OK) goto done;
    stage = "发送请求";
    for (size_t sent = 0; sent < size;) {
        size_t wrote = 0;
        if (BIO_write_ex(io, request + sent, size - sent, &wrote)) sent += wrote;
        else if (!wait_io(io, deadline)) goto done;
    }
    stage = "接收响应";
    wire = malloc(MAX_WIRE + 1);
    if (!wire) goto done;
    size_t used = 0;
    while (used < MAX_WIRE) {
        int got = BIO_read(io, wire + used, (int)(MAX_WIRE - used));
        if (got > 0) used += (size_t)got;
        else if (!BIO_should_retry(io)) break;
        else if (!wait_io(io, deadline)) goto done;
    }
    stage = "HTTP 状态或响应格式";
    if (used == MAX_WIRE || memchr(wire, 0, used)) goto done;
    wire[used] = 0;
    char *payload = http_body(wire, SSL_get_shutdown(ssl) & SSL_RECEIVED_SHUTDOWN);
    if (payload) answer = strdup(payload);
done:
    if (!answer) fprintf(stderr, "[网络失败] %s%s\n", stage,
                         now_ms() >= deadline ? "（超时）" : "");
    free(wire);
    OPENSSL_cleanse(request, size);
    free(request);
    BIO_free_all(io);
    SSL_CTX_free(ctx);
    return answer;
}
