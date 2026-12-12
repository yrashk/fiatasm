/* File outputs shared by the CLI and the thin client. A successful fwrite
 * can still leave a buffered error for fclose to report. */
#ifndef FIAT_CLI_OUTPUT_H
#define FIAT_CLI_OUTPUT_H
#include <stdio.h>
#include <sys/stat.h>

static int finish_output(FILE *fp, const char *path, int failed) {
  if (!fp) failed = 1;
  else {
    if (ferror(fp)) failed = 1;
    if (fclose(fp) != 0) failed = 1;
  }
  if (failed) {
    fprintf(stderr, "fiat: cannot write %s\n", path);
    return 1;
  }
  return 0;
}

static int write_output(const char *path, const void *data, size_t n, int executable) {
  FILE *fp = fopen(path, "wb");
  int failed = fp && n && fwrite(data, 1, n, fp) != n;
  if (finish_output(fp, path, failed)) return 1;
  if (executable) chmod(path, 0755);
  return 0;
}
#endif
