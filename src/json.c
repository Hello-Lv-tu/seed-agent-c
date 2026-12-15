#include "json.h"
#include <stdlib.h>
#include <string.h>

void quote_inner(FILE *out, const char *text)
{
    for (const unsigned char *s = (const unsigned char *)text; *s; ++s) {
        if (*s < 32)
            fprintf(out, "\\u%04x", (unsigned)*s);
        else {
            if (*s == '"' || *s == '\\')
                putc('\\', out);
            putc(*s, out);
        }
    }
}

void quote(FILE *out, const char *text)
{
    putc('"', out);
    quote_inner(out, text);
    putc('"', out);
}

static int hex4(const char **p)
{
    int n = 0;
    for (int i = 0; i < 4; ++i) {
        char c = **p;
        if (c >= '0' && c <= '9') n = n * 16 + c - '0';
        else if (c >= 'A' && c <= 'F') n = n * 16 + c - 'A' + 10;
        else if (c >= 'a' && c <= 'f') n = n * 16 + c - 'a' + 10;
        else return -1;
        ++*p;
    }
    return n;
}

static int unicode(char **out, const char **p)
{
    int c = hex4(p);
    if (c >= 0xd800 && c <= 0xdbff) {
        if (strncmp(*p, "\\u", 2)) return 0;
        *p += 2;
        int low = hex4(p);
        if (low < 0xdc00 || low > 0xdfff) return 0;
        c = 0x10000 + ((c - 0xd800) << 10) + low - 0xdc00;
    }
    /* Embedded NUL is not representable in tool arguments. */
    if (c <= 0 || (c >= 0xdc00 && c <= 0xdfff)) return 0;
    if (c < 128) *(*out)++ = (char)(c);
    else {
        if (c < 2048) *(*out)++ = (char)(0xc0 | (c >> 6));
        else {
            if (c <= 0xffff) *(*out)++ = (char)(0xe0 | (c >> 12));
            else {
                *(*out)++ = (char)(0xf0 | (c >> 18));
                *(*out)++ = (char)(0x80 | ((c >> 12) & 63));
            }
            *(*out)++ = (char)(0x80 | ((c >> 6) & 63));
        }
        *(*out)++ = (char)(0x80 | (c & 63));
    }
    return 1;
}

static char *decode(const char **p)
{
    if (**p != '"') return NULL;
    ++*p;
    const char *s = *p;
    /* Escape decoding never grows a UTF-8 string. Size storage by this token. */
    while (*s && *s != '"') {
        if (*s == '\\' && s[1]) ++s;
        ++s;
    }
    if (!*s) return NULL;
    size_t cap = (size_t)(s - *p) + 1;
    char *buf = malloc(cap);
    if (!buf) return NULL;
    char *out = buf;
    const char escapes[] = "\"\\/bfnrt";
    int ok = 1;
    while (*p < s && ok) {
        unsigned char c = (unsigned char)*(*p)++;
        if (c < 32) ok = 0;
        else if (c != '\\') *out++ = (char)(c);
        else {
            char e = *(*p)++;
            const char *pos = strchr(escapes, e);
            if (e == 'u') ok = unicode(&out, p);
            else if (pos) *out++ = (char)("\"\\/\b\f\n\r\t"[pos - escapes]);
            else ok = 0;
        }
    }
    if (!ok) { free(buf); return NULL; }
    ++*p;
    *out = 0;
    return buf;
}

void json_free(Json *j)
{
    while (j) {
        Json *next = j->next;
        json_free(j->child);
        free(j->key);
        free(j->text);
        free(j);
        j = next;
    }
}

Json *field(const Json *j, const char *key)
{
    if (!j || *j->raw != '{') return NULL;
    for (Json *v = j->child; v; v = v->next)
        if (!strcmp(v->key, key)) return v;
    return NULL;
}

const char *string_field(const Json *j, const char *key)
{
    Json *v = field(j, key);
    return v ? v->text : NULL;
}

static void space(const char **p)
{
    *p += strspn(*p, " \r\n\t");
}

static int digits(const char **p)
{
    size_t n = strspn(*p, "0123456789");
    *p += n;
    return n > 0;
}

static int scalar(const char **p)
{
    const char *keywords[] = {"null", "false", "true"};
    for (size_t i = 0; i < sizeof keywords / sizeof *keywords; ++i) {
        size_t n = strlen(keywords[i]);
        if (!strncmp(*p, keywords[i], n)) { *p += n; return 1; }
    }
    if (**p == '-') ++*p;
    if (**p == '0') ++*p;
    else if (!digits(p)) return 0;
    if (**p == '.') { ++*p; if (!digits(p)) return 0; }
    if (**p == 'e' || **p == 'E') {
        ++*p;
        if (**p == '+' || **p == '-') ++*p;
        if (!digits(p)) return 0;
    }
    return 1;
}

static Json *parse(const char **p, int depth, int *budget)
{
    if (depth > 48 || --*budget < 0) return NULL;
    space(p);
    Json *j = calloc(1, sizeof *j);
    if (!j) return NULL;
    j->raw = *p;
    char c = **p;
    if (c == '"') {
        j->text = decode(p);
        if (!j->text) goto fail;
    } else if (c == '[' || c == '{') {
        char end = c == '[' ? ']' : '}';
        ++*p;
        space(p);
        Json **next = &j->child;
        if (**p != end) for (;;) {
            char *key = NULL;
            if (c == '{') {
                key = decode(p);
                space(p);
                if (!key || **p != ':' || field(j, key)) { free(key); goto fail; }
                ++*p;
            }
            *next = parse(p, depth + 1, budget);
            if (!*next) { free(key); goto fail; }
            (*next)->key = key;
            next = &(*next)->next;
            space(p);
            if (**p == end) break;
            if (**p != ',') goto fail;
            ++*p;
            space(p);
        }
        ++*p;
    } else if (!scalar(p)) goto fail;
    j->len = (size_t)(*p - j->raw);
    return j;
fail:
    json_free(j);
    return NULL;
}

Json *json_parse(const char *p)
{
    if (!p) return NULL;
    int budget = 8192;
    Json *j = parse(&p, 0, &budget);
    space(&p);
    if (*p) { json_free(j); return NULL; }
    return j;
}
