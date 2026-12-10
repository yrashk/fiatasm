/* fiat.h – C ABI of libfiat (SPEC §§8–9, validated by spikes/libfiat_test.c on x86-64 and AArch64). */
#ifndef FIAT_H
#define FIAT_H
#include <stdint.h>
#define FIAT_ABI 1
/* Slot order is ABI. Append only. Errors are negative: -1 not found, -2 denied, -3 io, -4 no memory, -5 bad handle.
 * ctx is the fiat_dev* itself, so an embedder may place its own state after the struct. */
typedef struct fiat_dev {
  int64_t (*read )(int64_t h, void *buf, int64_t n);         /* 0 bytes read, 0 = end   */
  int64_t (*write)(int64_t h, const void *buf, int64_t n);   /* 1 bytes written         */
  int64_t (*open )(const char *path, int64_t flags);         /* 2 handle                */
  int64_t (*close)(int64_t h);                               /* 3                       */
  int64_t (*exit )(int64_t code);                            /* 4 library hosts: longjmp */
  const char *(*arg)(int64_t i);                             /* 5 NULL past the end     */
  void   *(*mem  )(int64_t bytes);                           /* 6 zeroed, 4096-aligned  */
  int64_t (*dir  )(const char *path, void *buf, int64_t n);  /* 7 sorted names, NUL-separated */
  int64_t (*trace)(const void *record, int64_t n);           /* 8 NULL = off            */
  void *reserved[7];
} fiat_dev;

typedef struct fiat fiat;                /* one engine: memo + overlay. not thread safe  */
typedef struct { const uint8_t *data; int64_t size; } fiat_bytes;   /* valid until next call */
/* A trace callback receives the full execution tree. While installed, builds execute every
 * cell and report zero reused cells. The resident memo remains available for untraced builds. */
fiat      *fiat_new  (fiat_dev *dev);
int64_t    fiat_put  (fiat *, const char *path, const void *text, int64_t n); /* overlay  */
int64_t    fiat_drop (fiat *, const char *path);                              /* un-overlay */
int64_t    fiat_build(fiat *, const char *root);      /* 0 ok, else number of diagnostics */
fiat_bytes fiat_out  (fiat *);                        /* image of the last good build     */
fiat_bytes fiat_diag (fiat *);                        /* "path:line: message\n"...        */
fiat_bytes fiat_names(fiat *);                        /* "name value k\n", sorted         */
fiat_bytes fiat_relocs(fiat *);                       /* "offset width\n": where k = 1 was emitted */
fiat_bytes fiat_stats(fiat *);                        /* "rounds N\ncells N\nexecuted N\nreused N\n" */
int64_t    fiat_tune (fiat *, const char *path);      /* tuning file, or NULL for none    */
fiat_bytes fiat_provenance(fiat *);                   /* SPEC 13.1, JSON                  */
void       fiat_free (fiat *);
#endif
