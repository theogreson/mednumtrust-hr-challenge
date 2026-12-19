"""Create the database: HR data, secured views, chatbot role. Safe to run again."""
import os, subprocess, sys
from pathlib import Path
import psycopg
from psycopg import sql

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ADMIN = os.getenv("ADMIN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/mednumtrust")
RO_PASSWORD = os.getenv("CHATBOT_RO_PASSWORD", "change_me")
APP_PASSWORD = os.getenv("CHATBOT_APP_PASSWORD", "change_me")

def main():
    with psycopg.connect(ADMIN, autocommit=True) as con:
        con.execute("DROP SCHEMA IF EXISTS secure CASCADE")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "load_postgres.py"), "--url", ADMIN], check=True)
    with psycopg.connect(ADMIN) as con:
        # pgvector gets its own schema: the service role needs the vector type but must not reach schema public
        con.execute("CREATE SCHEMA IF NOT EXISTS ext")
        con.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA ext")
        con.execute("ALTER EXTENSION vector SET SCHEMA ext")
        con.execute("SET LOCAL search_path = public, ext")
        for role, password in (("chatbot_ro", RO_PASSWORD), ("chatbot_app", APP_PASSWORD)):
            if not con.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone():
                con.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE").format(sql.Identifier(role)))
            con.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(password)))
        for f in ("10_secure.sql", "20_app.sql"):
            con.execute((HERE / f).read_text(encoding="utf-8"))
    sys.path.insert(0, str(HERE.parent))
    from ingestion.load import load
    print("documents:", load())
    print("database ready")

if __name__ == "__main__":
    main()
