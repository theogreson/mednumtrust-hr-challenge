"""Tables found in the documents, as rows of named cells, for SQL (N14).

parse.py writes each table row as "Column: value | Column: value" (or "a | b | c" when the table has no header).
extract() groups the consecutive rows of a section into one table. load.py stores them in app.doc_tables and
app.doc_table_rows, and db/20_app.sql exposes typed views (expense caps, leave for family events, remote days...).
"""

def _cells(line):
    parts = [p.strip() for p in line.split(" | ")]
    if all(": " in p for p in parts):
        return dict(p.split(": ", 1) for p in parts)
    return {f"c{i}": p for i, p in enumerate(parts, 1)} if len(parts) >= 2 else None

def extract(source_id, sections):
    """[{table_id, source_id, locator, title, columns, rows}] for every run of table rows in a section."""
    tables = []
    for s in sections:
        run = []
        for line in s["text"].split("\n") + [""]:
            cells = _cells(line) if " | " in line else None
            if cells: run.append(cells); continue
            if len(run) >= 2 or (run and not any(k.startswith("c") and k[1:].isdigit() for k in run[0])):
                columns = list(dict.fromkeys(k for r in run for k in r))
                tables.append({"table_id": f"{source_id}#t{len(tables)}", "source_id": source_id, "locator": s["locator"],
                               "title": s["title"], "columns": columns, "rows": run})
            run = []
    return tables
