#ifndef SEED_JSON_H
#define SEED_JSON_H

#include <stdio.h>

/* Input must remain alive while using the tree. Strings are decoded separately. */
typedef struct Json {
    const char *raw;
    size_t len;
    char *key, *text;
    struct Json *child, *next;
} Json;

Json *json_parse(const char *source);
void json_free(Json *j);
Json *field(const Json *j, const char *key);
const char *string_field(const Json *j, const char *key);
void quote_inner(FILE *out, const char *text);
void quote(FILE *out, const char *text);

#endif
