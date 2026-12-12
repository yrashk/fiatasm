/* fiatd.c – Resident Unix-socket daemon around libfiat (SPEC §10.4, M8).
 *
 * Listens on $FIAT_SOCK (else .fiat/sock, mode 0600).
 * Protocol frame (little-endian, max 64 MiB):
 *   u32 len_rest | u32 id | u8 op_or_status | payload
 *
 * Each connection owns an isolated `fiat *` engine and overlay table so two
 * clients never observe each other's overlays. Early cutoff hashes the
 * comment-insensitive source tree so editing a comment triggers 0 rebuilds.
 */
#define _POSIX_C_SOURCE 200809L
#include "../include/fiat.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#define MAX_FRAME (64u * 1024u * 1024u)

enum {
  OP_HELLO = 1, OP_PUT = 2, OP_DROP = 3, OP_BUILD = 4,
  OP_OUT = 5, OP_DIAG = 6, OP_NAMES = 7, OP_RELOCS = 8, OP_TRACE = 9,
  OP_CANCEL = 10, OP_SHUT = 11
};
enum { ST_OK = 0, ST_BAD = 1, ST_FAIL = 2, ST_CANCEL = 3 };

/* Both signal handlers and client threads wake the main thread through this pipe.
   Its write end stays open until process exit, so a late writer cannot hit a reused fd. */
static volatile sig_atomic_t g_stop_fd = -1;

static void request_stop(void) {
  int saved = errno;
  const char wake = 0;
  /* EAGAIN means the pipe already contains a wakeup. */
  while (write(g_stop_fd, &wake, 1) < 0 && errno == EINTR) {}
  errno = saved;
}

static void on_sig(int s) { (void)s; request_stop(); }

static int set_nonblocking(int fd, int enabled) {
  int flags = fcntl(fd, F_GETFL);
  if (flags < 0) return -1;
  int wanted = enabled ? flags | O_NONBLOCK : flags & ~O_NONBLOCK;
  return wanted == flags ? 0 : fcntl(fd, F_SETFL, wanted);
}

static uint32_t rd32(const uint8_t *p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static void wr32(uint8_t *p, uint32_t v) {
  p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}

static int read_full(int fd, void *buf, size_t n) {
  uint8_t *p = (uint8_t *)buf;
  while (n > 0) {
    ssize_t r = read(fd, p, n);
    if (r <= 0) {
      if (r < 0 && errno == EINTR) continue;
      return -1;
    }
    p += r; n -= (size_t)r;
  }
  return 0;
}

static int write_full(int fd, const void *buf, size_t n) {
  const uint8_t *p = (const uint8_t *)buf;
  while (n > 0) {
    ssize_t w = write(fd, p, n);
    if (w <= 0) {
      if (w < 0 && errno == EINTR) continue;
      return -1;
    }
    p += w; n -= (size_t)w;
  }
  return 0;
}

static int send_frame(int fd, uint32_t id, uint8_t status, const void *payload, size_t plen) {
  if (plen + 5 > MAX_FRAME) return -1;
  uint8_t hdr[9];
  wr32(hdr + 0, (uint32_t)(5 + plen));
  wr32(hdr + 4, id);
  hdr[8] = status;
  if (write_full(fd, hdr, 9) != 0) return -1;
  if (plen > 0 && write_full(fd, payload, plen) != 0) return -1;
  return 0;
}

/* ---- Per-connection early cutoff for source-only builds ---- */
extern fiat_bytes fiat_overlay_input(fiat *f, const char *path);

typedef struct {
  fiat *eng;
  char *last_root;
  uint64_t last_hash;
  int have_good;
  uint64_t builds, cutoffs;
} Conn;

static uint64_t fnv_mix(uint64_t h, uint8_t b) { return (h ^ b) * 1099511628211ULL; }

static int source_space(uint8_t ch) { return ch == ' ' || ch == '\t' || ch == '\r'; }

static int is_path_directive(const uint8_t *head, size_t n) {
  return (n == 7 && !memcmp(head, "include", 7)) ||
         (n == 4 && !memcmp(head, "with", 4)) ||
         (n == 3 && !memcmp(head, "use", 3));
}

static int hash_unit(Conn *c, const char *path, uint64_t *h, int depth) {
  if (depth > 64) return -1;
  fiat_bytes overlay = fiat_overlay_input(c->eng, path);
  const uint8_t *buf = overlay.data;
  size_t n = (size_t)overlay.size;
  uint8_t *owned = NULL;
  if (!buf) {
    FILE *fp = fopen(path, "rb");
    if (!fp) return -1;
    long sz = fseek(fp, 0, SEEK_END) == 0 ? ftell(fp) : -1;
    if (sz < 0 || fseek(fp, 0, SEEK_SET) != 0) { fclose(fp); return -1; }
    owned = malloc(sz ? (size_t)sz : 1);
    if (!owned) { fclose(fp); return -1; }
    n = fread(owned, 1, (size_t)sz, fp);
    int complete = n == (size_t)sz && fgetc(fp) == EOF && !ferror(fp);
    fclose(fp);
    if (!complete) { free(owned); return -1; }
    buf = owned;
  }

  /* Preserve file boundaries even when a dependency is empty. */
  for (const char *p = path; *p; p++) *h = fnv_mix(*h, (uint8_t)*p);
  *h = fnv_mix(*h, 0);
  const char *slash = strrchr(path, '/');
  size_t dirlen = slash ? (size_t)(slash - path + 1) : 0;
  int rc = 0;
  for (size_t i = 0; i < n;) {
    size_t start = i;
    while (i < n && buf[i] != '\n') i++;
    size_t end = i;
    if (i < n) i++;
    while (start < end && source_space(buf[start])) start++;
    if (start == end || buf[start] == ';') continue;

    /* Follow literal source dependencies, including within isolated units.
       Allow a tab or an immediately adjacent string after the directive. */
    size_t arg = start;
    while (arg < end && !source_space(buf[arg]) && buf[arg] != '"') arg++;
    if (is_path_directive(buf + start, arg - start)) {
      while (arg < end && source_space(buf[arg])) arg++;
      if (arg < end && buf[arg] == '"') {
        size_t first = ++arg;
        while (arg < end && buf[arg] != '"') arg++;
        size_t len = arg - first;
        if (arg == end || !len || memchr(buf + first, 0, len)) { rc = -1; break; }
        size_t prefix = buf[first] == '/' ? 0 : dirlen;
        char *child = malloc(prefix + len + 1);
        if (!child) { rc = -1; break; }
        memcpy(child, path, prefix);
        memcpy(child + prefix, buf + first, len);
        child[prefix + len] = 0;
        rc = hash_unit(c, child, h, depth + 1);
        free(child);
        if (rc != 0) break;
      }
    }

    /* A file() path can come from an expression or a capture. Until we can
       track the resulting read, only take a cutoff for source-only builds.
       Ignore comments and literal contents using the language's quote rules. */
    size_t k = start;
    while (k < end && buf[k] != ';') {
      if (buf[k] == '"' || buf[k] == '\'') {
        uint8_t quote = buf[k++];
        if (quote == '\'') {
          if (end - k < 2 || buf[k + 1] != quote) { rc = -1; break; }
          k += 2;
        } else {
          while (k < end && buf[k] != quote) k++;
          if (k == end) { rc = -1; break; }
          k++;
        }
      } else {
        if (end - k >= 4 && !memcmp(buf + k, "file", 4)) { rc = -1; break; }
        k++;
      }
    }
    if (rc != 0) break;
    while (k > start && source_space(buf[k - 1])) k--;
    for (size_t j = start; j < k; j++) *h = fnv_mix(*h, buf[j]);
    *h = fnv_mix(*h, '\n');
  }
  free(owned);
  return rc;
}

static int64_t fs_open(const char *p, int64_t fl) { return open(p, fl ? (O_WRONLY|O_CREAT|O_TRUNC) : O_RDONLY, 0755); }
static int64_t fs_read(int64_t h, void *b, int64_t n) { return read((int)h, b, (size_t)n); }
static int64_t fs_write(int64_t h, const void *b, int64_t n) { return write((int)h, b, (size_t)n); }
static int64_t fs_close(int64_t h) { return close((int)h); }

static void handle_client(int cfd) {
  Conn c;
  memset(&c, 0, sizeof c);
  fiat_dev fs_dev;
  memset(&fs_dev, 0, sizeof fs_dev);
  fs_dev.open = fs_open; fs_dev.read = fs_read; fs_dev.write = fs_write; fs_dev.close = fs_close;
  c.eng = fiat_new(&fs_dev);
  if (!c.eng) return;

  for (;;) {
    uint8_t hdr[9];
    if (read_full(cfd, hdr, 9) != 0) break;
    uint32_t rest = rd32(hdr + 0);
    uint32_t id = rd32(hdr + 4);
    uint8_t op = hdr[8];
    if (rest < 5 || rest > MAX_FRAME) {
      send_frame(cfd, id, ST_BAD, "frame too large", 15);
      break;
    }
    size_t plen = (size_t)(rest - 5);
    uint8_t *pay = malloc(plen + 1);
    if (!pay) break;
    if (plen > 0 && read_full(cfd, pay, plen) != 0) { free(pay); break; }
    pay[plen] = 0;

    if (op == OP_HELLO) {
      /* Four-byte HELLO retains the original daemon-relative semantics.
       * Never chdir in a worker: all connections share a process. */
      char cwd[PATH_MAX];
      int same_dir = plen == 4 || (plen > 4 && getcwd(cwd, sizeof cwd) &&
                     strlen(cwd) == plen - 4 && !memcmp(pay + 4, cwd, plen - 4));
      uint8_t rep[4]; wr32(rep, FIAT_ABI);
      send_frame(cfd, id, same_dir && rd32(pay) == FIAT_ABI ? ST_OK : ST_BAD, rep, 4);
    } else if (op == OP_PUT) {
      uint8_t *nul = memchr(pay, 0, plen);
      if (!nul) { send_frame(cfd, id, ST_BAD, NULL, 0); }
      else {
        const char *path = (const char *)pay;
        const uint8_t *text = nul + 1;
        size_t tlen = plen - (size_t)(text - pay);
        int64_t rc = fiat_put(c.eng, path, text, (int64_t)tlen);
        send_frame(cfd, id, rc == 0 ? ST_OK : ST_BAD, NULL, 0);
      }
    } else if (op == OP_DROP) {
      const char *path = (const char *)pay;
      fiat_drop(c.eng, path);
      send_frame(cfd, id, ST_OK, NULL, 0);
    } else if (op == OP_BUILD) {
      const char *root = (const char *)pay;
      uint64_t h = 14695981039346656037ULL;
      int hok = hash_unit(&c, root, &h, 0);
      if (hok == 0 && c.have_good && c.last_root && !strcmp(c.last_root, root) && c.last_hash == h) {
        c.cutoffs++;
        uint8_t rep[4]; wr32(rep, 0);
        send_frame(cfd, id, ST_OK, rep, 4);
      } else {
        c.builds++;
        c.have_good = 0;
        int64_t rc = fiat_build(c.eng, root);
        if (rc == 0) {
          uint64_t after = 14695981039346656037ULL;
          if (hok == 0 && hash_unit(&c, root, &after, 0) == 0 && after == h) {
            char *saved_root = strdup(root);
            if (saved_root) {
              free(c.last_root);
              c.last_root = saved_root;
              c.last_hash = h;
              c.have_good = 1;
            }
          }
          uint8_t rep[4]; wr32(rep, 0);
          send_frame(cfd, id, ST_OK, rep, 4);
        } else {
          fiat_bytes d = fiat_diag(c.eng);
          send_frame(cfd, id, ST_FAIL, d.data, (size_t)d.size);
        }
      }
    } else if (op == OP_OUT) {
      fiat_bytes b = fiat_out(c.eng);
      send_frame(cfd, id, ST_OK, b.data, (size_t)b.size);
    } else if (op == OP_DIAG) {
      fiat_bytes b = fiat_diag(c.eng);
      send_frame(cfd, id, ST_OK, b.data, (size_t)b.size);
    } else if (op == OP_NAMES) {
      fiat_bytes b = fiat_names(c.eng);
      send_frame(cfd, id, ST_OK, b.data, (size_t)b.size);
    } else if (op == OP_RELOCS) {
      fiat_bytes b = fiat_relocs(c.eng);
      send_frame(cfd, id, ST_OK, b.data, (size_t)b.size);
    } else if (op == OP_TRACE) {
      char tbuf[128];
      int tn = snprintf(tbuf, sizeof tbuf, "builds %llu\ncutoffs %llu\n",
                        (unsigned long long)c.builds, (unsigned long long)c.cutoffs);
      send_frame(cfd, id, ST_OK, tbuf, (size_t)tn);
    } else if (op == OP_CANCEL) {
      send_frame(cfd, id, ST_OK, NULL, 0);
    } else if (op == OP_SHUT) {
      send_frame(cfd, id, ST_OK, NULL, 0);
      request_stop();
      free(pay);
      break;
    } else {
      send_frame(cfd, id, ST_BAD, NULL, 0);
    }
    free(pay);
  }

  free(c.last_root);
  fiat_free(c.eng);
}

static void *client_thread(void *arg) {
  int cfd = (int)(intptr_t)arg;
  handle_client(cfd);
  close(cfd);
  return NULL;
}

/* A pathname may have been replaced since bind or the stale-listener probe. */
static void unlink_same_socket(const char *path, const struct stat *saved) {
  struct stat now;
  if (lstat(path, &now) == 0 && S_ISSOCK(now.st_mode) &&
      now.st_dev == saved->st_dev && now.st_ino == saved->st_ino)
    unlink(path);
}

static void reclaim_stale_socket(const struct sockaddr_un *addr) {
  struct stat old;
  if (lstat(addr->sun_path, &old) || !S_ISSOCK(old.st_mode)) return;
  int probe = socket(AF_UNIX, SOCK_STREAM, 0);
  if (probe < 0) return;
  /* A full backlog is still a live listener. Only a refusal means stale. */
  if (set_nonblocking(probe, 1) == 0 &&
      connect(probe, (const struct sockaddr *)addr, sizeof *addr) < 0 && errno == ECONNREFUSED)
    unlink_same_socket(addr->sun_path, &old);
  close(probe);
}

int main(int argc, char **argv) {
  const char *sock_path = getenv("FIAT_SOCK");
  if (argc > 1) sock_path = argv[1];
  if (!sock_path || !*sock_path) {
    mkdir(".fiat", 0700);
    sock_path = ".fiat/sock";
  }

  int wake[2];
  if (pipe(wake) != 0 || set_nonblocking(wake[1], 1) != 0) {
    perror("fiatd: shutdown pipe"); return 1;
  }
  g_stop_fd = wake[1];
  signal(SIGPIPE, SIG_IGN);
  struct sigaction stop = {0};
  stop.sa_handler = on_sig;
  sigemptyset(&stop.sa_mask);
  if (sigaction(SIGINT, &stop, NULL) != 0 || sigaction(SIGTERM, &stop, NULL) != 0) {
    perror("fiatd: sigaction"); return 1;
  }

  int sfd = socket(AF_UNIX, SOCK_STREAM, 0);
  if (sfd < 0) { perror("fiatd: socket"); return 1; }
  if (set_nonblocking(sfd, 1) != 0) {
    perror("fiatd: nonblocking listener"); close(sfd); return 1;
  }
  struct sockaddr_un addr;
  memset(&addr, 0, sizeof addr);
  addr.sun_family = AF_UNIX;
  if (strlen(sock_path) >= sizeof addr.sun_path) {
    fprintf(stderr, "fiatd: socket path too long\n"); close(sfd); return 1;
  }
  strcpy(addr.sun_path, sock_path);
  reclaim_stale_socket(&addr);
  if (bind(sfd, (struct sockaddr *)&addr, sizeof addr) != 0) {
    perror("fiatd: bind"); close(sfd); return 1;
  }
  struct stat bound;
  if (lstat(sock_path, &bound) != 0 || !S_ISSOCK(bound.st_mode)) {
    fprintf(stderr, "fiatd: socket path changed during startup\n"); close(sfd); return 1;
  }
  if (chmod(sock_path, 0600) != 0 || listen(sfd, 16) != 0) {
    perror("fiatd: socket setup"); unlink_same_socket(sock_path, &bound); close(sfd); return 1;
  }

  struct pollfd inputs[] = {{wake[0], POLLIN, 0}, {sfd, POLLIN, 0}};
  int status = 0;
  for (;;) {
    if (poll(inputs, 2, -1) < 0) {
      if (errno == EINTR) continue;
      perror("fiatd: poll"); status = 1; break;
    }
    if (inputs[0].revents) break;
    if (!(inputs[1].revents & POLLIN)) {
      fprintf(stderr, "fiatd: socket listener stopped\n"); status = 1; break;
    }

    int cfd = accept(sfd, NULL, NULL);
    if (cfd < 0) {
      if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK ||
          errno == ECONNABORTED) continue;
      perror("fiatd: accept"); status = 1; break;
    }

    /* BSD sockets can inherit O_NONBLOCK. Protocol IO runs on blocking worker sockets. */
    pthread_t th;
    if (set_nonblocking(cfd, 0) == 0 &&
        pthread_create(&th, NULL, client_thread, (void *)(intptr_t)cfd) == 0) {
      pthread_detach(th);
    } else {
      close(cfd);
    }
  }

  unlink_same_socket(sock_path, &bound);
  close(sfd);
  return status;
}
