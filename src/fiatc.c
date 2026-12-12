/* fiatc.c – Thin client for fiatd with transparent in-process libfiat fallback (SPEC §10.4, M8).
 *
 * Usage: fiat-client [--abi N] IN.fi OUT
 * Connects to $FIAT_SOCK (else .fiat/sock), runs HELLO + BUILD + OUT.
 * If no daemon is running, ABI mismatches, or the daemon dies mid-build,
 * falls back transparently to in-process libfiat and writes the exact same bytes.
 */
#define _POSIX_C_SOURCE 200809L
#include "../include/fiat.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include "cli_output.h"
#include <sys/un.h>
#include <unistd.h>

enum { OP_HELLO = 1, OP_BUILD = 4, OP_OUT = 5 };
enum { ST_OK = 0, ST_FAIL = 2 };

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
    if (r <= 0) { if (r < 0 && errno == EINTR) continue; return -1; }
    p += r; n -= (size_t)r;
  }
  return 0;
}
static int write_full(int fd, const void *buf, size_t n) {
  const uint8_t *p = (const uint8_t *)buf;
  while (n > 0) {
    ssize_t w = write(fd, p, n);
    if (w <= 0) { if (w < 0 && errno == EINTR) continue; return -1; }
    p += w; n -= (size_t)w;
  }
  return 0;
}

static int rpc(int fd, uint32_t id, uint8_t op, const void *pay, size_t plen,
               uint8_t *st, uint8_t **out_p, size_t *out_n) {
  uint8_t hdr[9];
  wr32(hdr + 0, (uint32_t)(5 + plen)); wr32(hdr + 4, id); hdr[8] = op;
  if (write_full(fd, hdr, 9) != 0) return -1;
  if (plen && write_full(fd, pay, plen) != 0) return -1;
  if (read_full(fd, hdr, 9) != 0) return -1;
  uint32_t rest = rd32(hdr + 0);
  if (rest < 5) return -1;
  *st = hdr[8];
  size_t rn = (size_t)(rest - 5);
  uint8_t *rb = malloc(rn + 1);
  if (!rb) return -1;
  if (rn && read_full(fd, rb, rn) != 0) { free(rb); return -1; }
  rb[rn] = 0;
  *out_p = rb; *out_n = rn;
  return 0;
}

/* Fallback POSIX filesystem device for in-process libfiat */
static int64_t fs_open(const char *p, int64_t fl) { return open(p, fl ? (O_WRONLY|O_CREAT|O_TRUNC) : O_RDONLY, 0755); }
static int64_t fs_read(int64_t h, void *b, int64_t n) { return read((int)h, b, (size_t)n); }
static int64_t fs_write(int64_t h, const void *b, int64_t n) { return write((int)h, b, (size_t)n); }
static int64_t fs_close(int64_t h) { return close((int)h); }

static int run_in_process(const char *in_path, const char *out_path) {
  fiat_dev dev;
  memset(&dev, 0, sizeof dev);
  dev.open = fs_open; dev.read = fs_read; dev.write = fs_write; dev.close = fs_close;
  fiat *f = fiat_new(&dev);
  if (!f) return 1;
  int64_t rc = fiat_build(f, in_path);
  if (rc != 0) {
    fiat_bytes d = fiat_diag(f);
    if (d.size) fwrite(d.data, 1, (size_t)d.size, stderr);
    fiat_free(f);
    return 1;
  }
  fiat_bytes o = fiat_out(f);
  int w = write_output(out_path, o.data, (size_t)o.size, 1);
  fiat_free(f);
  return w;
}

int main(int argc, char **argv) {
  uint32_t client_abi = FIAT_ABI;
  int a = 1;
  if (a + 1 < argc && !strcmp(argv[a], "--abi")) {
    client_abi = (uint32_t)atoi(argv[a + 1]);
    a += 2;
  }
  if (argc - a < 2) {
    fprintf(stderr, "usage: fiat-client [--abi N] IN.fi OUT\n");
    return 2;
  }
  const char *in_path = argv[a], *out_path = argv[a + 1];
  const char *sock_path = getenv("FIAT_SOCK");
  if (!sock_path || !*sock_path) sock_path = ".fiat/sock";

  int sfd = socket(AF_UNIX, SOCK_STREAM, 0);
  if (sfd >= 0) {
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof addr);
    addr.sun_family = AF_UNIX;
    if (strlen(sock_path) < sizeof addr.sun_path) {
      strcpy(addr.sun_path, sock_path);
      if (connect(sfd, (struct sockaddr *)&addr, sizeof addr) == 0) {
        /* Even an absolute root may read a relative file(). Old daemons
         * reject the extended HELLO, which safely selects local execution. */
        uint8_t hello[4 + PATH_MAX], st = 0; uint8_t *rp = NULL; size_t rn = 0;
        wr32(hello, client_abi);
        char *cwd = (char *)hello + 4;
        if (getcwd(cwd, PATH_MAX) &&
            rpc(sfd, 1, OP_HELLO, hello, 4 + strlen(cwd), &st, &rp, &rn) == 0 && st == ST_OK) {
          free(rp); rp = NULL;
          if (rpc(sfd, 2, OP_BUILD, in_path, strlen(in_path), &st, &rp, &rn) == 0) {
            if (st == ST_FAIL) {
              if (rn) fwrite(rp, 1, rn, stderr);
              free(rp); close(sfd);
              return 1;
            }
            free(rp); rp = NULL;
            if (st == ST_OK && rpc(sfd, 3, OP_OUT, NULL, 0, &st, &rp, &rn) == 0 && st == ST_OK) {
              int w = write_output(out_path, rp, rn, 1);
              free(rp); close(sfd);
              return w;
            }
          }
        }
        free(rp);
      }
    }
    close(sfd);
  }
  /* Fallback to in-process libfiat on no daemon, ABI mismatch, or mid-build disconnect */
  return run_in_process(in_path, out_path);
}
