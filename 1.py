import sqlite3

conn = sqlite3.connect("data/embodied_daily.sqlite3")
conn.execute("PRAGMA foreign_keys=ON")
conn.execute(
    "DELETE FROM runs WHERE run_date IN (?, ?)",
    ("2026-12-11", "2026-12-19"),
)
conn.commit()
conn.close()
print("done")