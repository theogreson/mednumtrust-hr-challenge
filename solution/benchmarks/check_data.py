"""Look for inconsistencies in the HR data. Read only: the data is never changed, because the expected answers are computed from it.
check_data.py            prints a table; a count above 0 needs a look, it is not always an error."""
import os, sys
from pathlib import Path
import psycopg
URL = os.getenv("ADMIN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/mednumtrust")
TODAY = "DATE '2026-12-01'"
CURRENT = f"(SELECT DISTINCT ON (employee_id) employee_id, base_salary FROM salaries WHERE effective_date <= {TODAY} ORDER BY employee_id, effective_date DESC) s JOIN employees e USING (employee_id) JOIN job_positions p USING (position_id) JOIN salary_grid g USING (grade) WHERE e.termination_date IS NULL AND e.contract_type IN ('CDI', 'CDD')"
OVERLAP = "leave_requests a JOIN leave_requests b ON a.employee_id = b.employee_id AND a.request_id < b.request_id AND a.start_date <= b.end_date AND b.start_date <= a.end_date WHERE a.status = 'approved' AND b.status = 'approved'"
CHECKS = {
    "People": {
        "left before being hired": "employees WHERE termination_date < hire_date",
        "status does not match the leaving date": "employees WHERE (status = 'terminated') <> (termination_date IS NOT NULL)",
        "hired or left after today": f"employees WHERE hire_date > {TODAY} OR termination_date > {TODAY}",
        "same first and last name": "(SELECT 1 FROM employees GROUP BY first_name, last_name HAVING COUNT(*) > 1) x",
        "same work e-mail": "(SELECT 1 FROM employees GROUP BY work_email HAVING COUNT(*) > 1) x",
        "active people without a manager (1 expected: the CEO)": "employees WHERE termination_date IS NULL AND manager_id IS NULL",
        "active people whose manager has left": "employees e JOIN employees m ON m.employee_id = e.manager_id WHERE e.termination_date IS NULL AND m.termination_date IS NOT NULL",
        "hired before the age of 16": "employees WHERE hire_date < birth_date + INTERVAL '16 years'"},
    "Pay": {
        "active people without a current salary": f"employees e WHERE termination_date IS NULL AND NOT EXISTS (SELECT 1 FROM salaries s WHERE s.employee_id = e.employee_id AND effective_date <= {TODAY})",
        "salary dated before hiring or after today": f"salaries s JOIN employees e USING (employee_id) WHERE s.effective_date < e.hire_date OR s.effective_date > {TODAY}",
        "two salaries on the same day": "(SELECT 1 FROM salaries GROUP BY employee_id, effective_date HAVING COUNT(*) > 1) x",
        "paid below the grade minimum": CURRENT + " AND s.base_salary < g.min_salary",
        "paid above the grade maximum": CURRENT + " AND s.base_salary > g.max_salary"},
    "Leave": {
        "ends before it starts": "leave_requests WHERE end_date < start_date",
        "outside the person's employment dates": "leave_requests l JOIN employees e USING (employee_id) WHERE l.start_date < e.hire_date OR l.end_date > e.termination_date",
        "pairs of approved leaves that overlap": OVERLAP,
        "  of which two sick leaves (days counted twice)": OVERLAP + " AND a.leave_type_code = 'MAL' AND b.leave_type_code = 'MAL'",
        "negative balance": "leave_balances WHERE accrued_days + carried_over_days - taken_days < 0",
        "more than 5 days carried over": "leave_balances WHERE carried_over_days > 5",
        "2026 paid leave taken differs from approved requests": "leave_balances b WHERE year = 2026 AND leave_type_code = 'CP' AND taken_days <> COALESCE((SELECT SUM(working_days) FROM leave_requests l WHERE l.employee_id = b.employee_id AND l.leave_type_code = 'CP' AND l.status = 'approved' AND EXTRACT(YEAR FROM start_date) = 2026), 0)"},
    "Training and reviews": {
        "past session still marked enrolled": f"training_enrollments WHERE status = 'enrolled' AND session_date < {TODAY}",
        "completed in the future": f"training_enrollments WHERE status = 'completed' AND session_date > {TODAY}",
        "same person enrolled twice in a session": "(SELECT 1 FROM training_enrollments GROUP BY employee_id, training_id, session_date HAVING COUNT(*) > 1) x",
        "rating outside 1 to 5": "performance_reviews WHERE rating NOT BETWEEN 1 AND 5",
        "review before the hiring year": "performance_reviews r JOIN employees e USING (employee_id) WHERE review_year < EXTRACT(YEAR FROM hire_date)"},
    "Recruitment": {
        "closed before opening": "job_postings WHERE close_date < open_date",
        "filled without a closing date, or open with one": "job_postings WHERE (status = 'filled' AND close_date IS NULL) OR (status = 'open' AND close_date IS NOT NULL)",
        "filled without a hired applicant": "job_postings p WHERE status = 'filled' AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.posting_id = p.posting_id AND stage = 'hired')",
        "application before the posting": "applications a JOIN job_postings p USING (posting_id) WHERE applied_date < open_date"}}

def run():
    with psycopg.connect(URL) as con:
        con.read_only = True
        return [(group, name, con.execute("SELECT COUNT(*) FROM " + sql).fetchone()[0]) for group, checks in CHECKS.items() for name, sql in checks.items()]

if __name__ == "__main__":
    print("| Area | Check | Found |\n|---|---|---|")
    for group, name, n in run(): print(f"| {group} | {name} | {f'**{n}**' if n else 0} |")
