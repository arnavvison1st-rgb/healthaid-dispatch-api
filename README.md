# HealthAid Emergency Medical Dispatch API

A complete small Python API project: medical supplies, patients, aid requests and triage logs,
two roles (dispatcher and patient), rules (request limit, rental period, fees, surcharge) and
data saved in JSON files. No database.

## Run
    pip install -r requirements.txt
    uvicorn main:app --reload
Open http://127.0.0.1:8000/docs

The first start creates `supplies.json`, `patients.json`, `requests.json` and `triage_logs.json`
next to `main.py`.
**Clean start:** stop the server, delete those four files, start the server.

## Roles
Send a header `X-Role: dispatcher` or `X-Role: patient` (in /docs, type it into the `x-role` box).
No header or an unknown role gives 401; a known role that is not allowed gives 403.
`GET /health`, `GET /supplies` and `GET /supplies/{id}` need no role.

## Life of an aid request
    requested --> dispatched --> returned
        |
        +--> cancelled
A patient asks (`POST /requests`), the dispatcher dispatches (`PATCH /requests/{id}/status`),
and the supply comes back through `POST /requests/{id}/return`, which works out the cost.
Only a `requested` request can be cancelled.

## Rules
Rental = 7 days, counted from the day of dispatch. A patient has at most 3 active requests, and
never two for the same supply. Critical-only supplies (oxygen) need a patient with a verified
critical ID. Units must be free. Cost = daily fee x quantity x 7, + Rs 200 for an `emergency`
request, + Rs 150 per late day per unit. No deleting a supply or patient with active requests.
Level-5 triage logs cannot be deleted. (Constants at the top of `main.py`.)

## Testing
1. Clean start (see above).
2. Try the endpoints by hand in /docs.
3. Or run the automatic checks (needs a clean start): `python check_healthaid.py`
   (30 checks; optional argument: server URL, e.g. `python check_healthaid.py http://127.0.0.1:8010`)
4. Restart test by hand: stop the server, start it, check `GET /supplies` and `GET /requests`
   still show your data.

`?today=YYYY-MM-DD` on create request, dispatch, return, triage log and `GET /stats` pretends
today is that date, so late returns and overdue dispatches can be tested without waiting.

## Endpoints (27)
| Group | Endpoints |
|---|---|
| system | `GET /health`, `GET /stats` |
| supplies | `GET /supplies`, `GET /supplies/{id}`, `POST /supplies`, `PATCH /supplies/{id}`, `DELETE /supplies/{id}`, `POST /supplies/{id}/restock`, `GET /supplies/{id}/requests` |
| patients | `POST /patients`, `GET /patients`, `GET /patients/{id}`, `PATCH /patients/{id}`, `DELETE /patients/{id}`, `POST /patients/{id}/verify-critical`, `GET /patients/{id}/requests` |
| requests | `POST /requests`, `GET /requests`, `GET /requests/{id}`, `PATCH /requests/{id}/status`, `POST /requests/{id}/return`, `DELETE /requests/{id}`, `GET /requests/{id}/triage-logs` |
| triage logs | `POST /triage-logs`, `GET /triage-logs`, `GET /triage-logs/{id}`, `DELETE /triage-logs/{id}` |

## Files
- `main.py` - the whole API, five sections: settings, storage, models, helpers, endpoints
- `check_healthaid.py` - automatic test checklist
- `requirements.txt`, `.gitignore`
