"""
check_healthaid.py  -  runs the whole test checklist against a RUNNING HealthAid API
===================================================================================
You do NOT need to understand every line of this file. It does by machine what
you would do by hand in /docs: send a request, and compare the status code
(and sometimes one value in the reply) with what we expect.

HOW TO USE IT
    1. Stop the server, delete supplies.json, patients.json, requests.json and
       triage_logs.json (the script needs a CLEAN start), then start the server again:
            uvicorn main:app
    2. In a second terminal (once):   pip install requests
    3. Run:                           python check_healthaid.py
       To test a server on another port:  python check_healthaid.py http://127.0.0.1:8010
    4. Every line says PASS or FAIL. To run it again, repeat from step 1.

The restart test cannot be automated here. Do it by hand at the end:
stop the server, start it again, and call GET /supplies and GET /requests.
"""
import sys
from datetime import date, timedelta

import requests

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
DIS = {"X-Role": "dispatcher"}
PAT = {"X-Role": "patient"}

passed = 0
failed = 0


def check(name, response, expected_status, field=None, expected=None):
    """Compare the status code. If `field` is given, ALSO compare that one value
    in the reply with `expected`. Example: field="id", expected=5 means
    'the reply must contain "id": 5'."""
    global passed, failed
    ok = response.status_code == expected_status
    got_value = None
    if ok and field is not None:
        got_value = response.json().get(field)
        ok = got_value == expected
    if ok:
        passed = passed + 1
        print("PASS  " + name)
    else:
        failed = failed + 1
        message = "FAIL  " + name + "   (got " + str(response.status_code) + \
                  ", expected " + str(expected_status) + ")"
        if field is not None:
            message = message + "   " + field + " was " + str(got_value) + ", expected " + str(expected)
        print(message)


def get(path, headers=None):
    return requests.get(BASE + path, headers=headers)


def post(path, body=None, headers=None):
    return requests.post(BASE + path, json=body, headers=headers)


def patch(path, body, headers=None):
    return requests.patch(BASE + path, json=body, headers=headers)


def delete(path, headers=None):
    return requests.delete(BASE + path, headers=headers)


def day(n):
    """The date n days from today, as text (YYYY-MM-DD)."""
    return (date.today() + timedelta(days=n)).isoformat()


# ---------------------------------------------------------------- clean start?
try:
    start_supplies = get("/supplies").json()
    start_patients = get("/patients", DIS).json()
    start_requests = get("/requests", DIS).json()
    start_logs = get("/triage-logs", DIS).json()
except requests.exceptions.ConnectionError:
    print("Cannot reach the server at " + BASE + ". Is it running?")
    sys.exit(1)
if len(start_supplies) != 4 or len(start_patients) != 2 or len(start_requests) != 0 or len(start_logs) != 0:
    print("The data is not a clean start. Stop the server, delete supplies.json,")
    print("patients.json, requests.json and triage_logs.json, start the server again, then re-run.")
    sys.exit(1)

print("\n--- 1. Health and browsing (no role needed) ---")
check("GET /health", get("/health"), 200)
check("GET /supplies/1 shows available_stock", get("/supplies/1"), 200, "available_stock", 3)
check("GET /supplies/99 unknown supply", get("/supplies/99"), 404)

print("\n--- 2. Roles on adding a supply ---")
new_supply = {"name": "Pulse Oximeter", "category": "equipment", "daily_fee": 40, "total_stock": 6}
check("POST /supplies without a role -> 401", post("/supplies", new_supply), 401)
check("POST /supplies as patient -> 403", post("/supplies", new_supply, PAT), 403)
check("POST /supplies as dispatcher -> 201", post("/supplies", new_supply, DIS), 201, "id", 5)
check("POST /supplies duplicate -> 409", post("/supplies", new_supply, DIS), 409)

print("\n--- 3. Validation (422) ---")
check("negative daily_fee", post("/supplies", {**new_supply, "name": "Thing", "daily_fee": -5}, DIS), 422)

print("\n--- 4. Patients ---")
rohan = {"name": "Rohan Das", "phone": "9988776655", "blood_group": "A+"}
check("POST /patients as dispatcher", post("/patients", rohan, DIS), 201, "id", 3)
check("POST /patients duplicate phone -> 409", post("/patients", {**rohan, "name": "Other Person"}, DIS), 409)

print("\n--- 5. Asking for supplies: happy path and the rules ---")
check("patient 1 asks for a wheelchair", post("/requests", {"patient_id": 1, "supply_id": 2}, PAT), 201, "id", 1)
check("same patient, same supply again -> 409", post("/requests", {"patient_id": 1, "supply_id": 2}, PAT), 409)
check("patient 2 (no critical ID) asks for oxygen -> 409", post("/requests", {"patient_id": 2, "supply_id": 1}, PAT), 409)
check("patient 1 asks for all 3 oxygen units (emergency)",
      post("/requests", {"patient_id": 1, "supply_id": 1, "quantity": 3, "priority": "emergency"}, PAT), 201, "id", 2)
check("oxygen now shows 0 available", get("/supplies/1"), 200, "available_stock", 0)
check("patient 1 asks for a nebulizer (third request)", post("/requests", {"patient_id": 1, "supply_id": 3}, PAT), 201, "id", 3)
check("patient 1 asks for a 4th active request -> 409 (limit)",
      post("/requests", {"patient_id": 1, "supply_id": 4}, PAT), 409)

print("\n--- 6. Status changes (dispatch / cancel) ---")
check("patient tries to dispatch -> 403", patch("/requests/1/status", {"status": "dispatched"}, PAT), 403)
check("patient cancels request 3", patch("/requests/3/status", {"status": "cancelled"}, PAT), 200, "status", "cancelled")
check("dispatch request 1 (due in 7 days)", patch("/requests/1/status", {"status": "dispatched"}, DIS), 200, "due_on", day(7))
check("dispatch request 2", patch("/requests/2/status", {"status": "dispatched"}, DIS), 200, "status", "dispatched")
check("'returned' through the status endpoint -> 409", patch("/requests/1/status", {"status": "returned"}, DIS), 409)

print("\n--- 7. Time travel with ?today= (overdue) ---")
check("8 days later both dispatches are overdue", get("/stats?today=" + day(8), DIS), 200, "overdue_requests", 2)

print("\n--- 8. Returning and costs ---")
check("return request 1 three days late: 700 + 3 x 150 = 1150",
      post("/requests/1/return?today=" + day(10), None, DIS), 200, "total_cost", 1150)
check("return request 1 again -> 409", post("/requests/1/return", None, DIS), 409)
check("return request 2 on the due date: 250 x 3 x 7 + 200 = 5450",
      post("/requests/2/return?today=" + day(7), None, DIS), 200, "total_cost", 5450)

print("\n--- 9. Triage logs ---")
log = {"request_id": 1, "responder_name": "Dr. Kiran", "triage_level": 5, "notes": "Needs oxygen at all times"}
check("log on a returned request", post("/triage-logs", log, DIS), 201, "id", 1)
check("log on a cancelled request -> 409", post("/triage-logs", {**log, "request_id": 3}, DIS), 409)
check("delete a level-5 log -> 409", delete("/triage-logs/1", DIS), 409)

print("\n--- 10. The report ---")
check("GET /stats: revenue 1150 + 5450 = 6600", get("/stats", DIS), 200, "total_revenue_collected", 6600)

print("\nPassed: " + str(passed) + "   Failed: " + str(failed))
print("Now do the restart test by hand: stop the server, start it, call GET /supplies and GET /requests.")
sys.exit(1 if failed > 0 else 0)
