// Exercise the public SQLite API. Each invocation uses a fresh database.
#include "sqlite3.h"
#include <stdio.h>
#include <stdlib.h>

static void check(sqlite3 *db, int rc) {
  if (rc != SQLITE_OK) {
    fprintf(stderr, "SQLite %d: %s\n", rc, sqlite3_errmsg(db));
    exit(1);
  }
}

static int row(void *arg, int n, char **values, char **names) {
  (void)arg;
  (void)names;
  for (int i = 0; i < n; ++i)
    printf("%s%c", values[i] ? values[i] : "NULL", i + 1 == n ? '\n' : '|');
  return 0;
}

static void workload(void) {
  sqlite3 *db = NULL;
  int rc = sqlite3_open(":memory:", &db);
  check(db, rc);
  check(db, sqlite3_exec(db,
      "PRAGMA temp_store=MEMORY;"
      "CREATE TABLE t(id INTEGER PRIMARY KEY, k INTEGER, s TEXT);"
      "BEGIN;", NULL, NULL, NULL));
  sqlite3_stmt *stmt;
  check(db, sqlite3_prepare_v2(db, "INSERT INTO t VALUES(?1,?2,printf('row-%05d',?1))",
                              -1, &stmt, NULL));
  for (int i = 1; i <= 4096; ++i) {
    check(db, sqlite3_bind_int(stmt, 1, i));
    check(db, sqlite3_bind_int(stmt, 2, i * 37 % 101));
    if (sqlite3_step(stmt) != SQLITE_DONE)
      check(db, sqlite3_errcode(db));
    check(db, sqlite3_reset(stmt));
  }
  check(db, sqlite3_finalize(stmt));
  check(db, sqlite3_exec(db,
      "COMMIT; CREATE INDEX by_k ON t(k);"
      "BEGIN; DELETE FROM t WHERE k<32; ROLLBACK;"
      "SELECT count(*),sum(id),min(s),max(s) FROM t;"
      "UPDATE t SET k=k+5 WHERE id%11=0;"
      "SELECT a.k,count(*),sum(b.k),sum(a.id*b.id) FROM t a"
      " JOIN t b ON b.id=a.id+1 WHERE a.k BETWEEN 8 AND 22"
      " GROUP BY a.k ORDER BY sum(b.k) DESC,a.k;"
      "SELECT substr(s,1,7),count(*) FROM t GROUP BY 1 ORDER BY 2 DESC,1 LIMIT 8;"
      "SELECT sum(id),avg(k),sum(length(s)) FROM t;"
      "PRAGMA integrity_check;", row, NULL, NULL));
  check(db, sqlite3_close(db));
}

int main(int argc, char **argv) {
  int n = argc > 1 ? atoi(argv[1]) : 1;
  for (int i = 0; i < n; ++i)
    workload();
  return 0;
}
