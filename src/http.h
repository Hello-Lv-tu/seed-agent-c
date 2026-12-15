#ifndef SEED_HTTP_H
#define SEED_HTTP_H

/* POST to the Chat Completions endpoint. On success caller owns the response. */
char *post_chat(const char *base, const char *key, const char *body, unsigned timeout_s);
char *http_body(char *wire, int clean_close);

#endif
