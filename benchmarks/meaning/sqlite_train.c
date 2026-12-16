// Training only. The timed driver uses a different schema and SQL workload.
#include "sqlite3.h"
int main(void) {
  sqlite3 *db;
  if (sqlite3_open(":memory:", &db)) return 1;
  int rc = sqlite3_exec(db,
      "CREATE TABLE items(id INTEGER PRIMARY KEY, category, name);"
      "WITH RECURSIVE seq(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM seq WHERE x<2000)"
      " INSERT INTO items SELECT x,x%17,printf('item%d',x) FROM seq;"
      "CREATE INDEX lookup ON items(category,name);"
      "SELECT category, count(*), max(name) FROM items GROUP BY category;"
      "SELECT name FROM items WHERE category=3 ORDER BY id DESC;"
      "DELETE FROM items WHERE category=10;", 0, 0, 0);
  return sqlite3_close(db) || rc;
}
