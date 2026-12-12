
"""
main.py  -  HealthAid Emergency Medical Dispatch API  (a COMPLETE small project)
================================================================================
WHAT THIS PROGRAM IS
    An API that lends out emergency medical supplies (oxygen concentrators,
    wheelchairs, nebulizers, first-aid kits) to patients. It has:
      * four kinds of data (MODELS):  supplies, patients, aid requests, triage logs
      * two ROLES:                    patient and dispatcher
      * business RULES:               request limit, rental period, fees, surcharge
      * data that SURVIVES a restart: four JSON files, no database
    Everything in it uses ideas from our classes: dictionaries, lists, loops,
    functions, API endpoints, Pydantic models, status codes and file handling.

HOW TO RUN IT
    1. Install once:      pip install -r requirements.txt
    2. Start the server:  uvicorn main:app --reload
    3. Open:              http://127.0.0.1:8000/docs
    4. The first start creates supplies.json, patients.json, requests.json and
       triage_logs.json next to this file. To start again from scratch: stop
       the server, delete the four files, start the server.

HOW THE ROLES WORK (a simple stand-in for a real login)
    Every request may carry a HEADER named X-Role. Its value is either
        dispatcher  (runs the service: supplies, patients, dispatching, reports)
        patient     (asks for supplies, looks at requests, cancels a request)
    In /docs, every endpoint that needs a role shows an "x-role" box. Type the
    role there.
        no header, or an unknown role  ->  401 (we do not know who you are)
        a known role that is not allowed -> 403 (we know you, but you may not)

THE LIFE OF AN AID REQUEST
        requested --> dispatched --> returned
            |
            +--> cancelled
    * requested : the patient asked; the units are reserved for them.
    * dispatched: the dispatcher sent the supply out. The rental clock starts
                  NOW: due date = dispatch date + 7 days.
    * returned  : the supply came back (use POST /requests/{id}/return, which
                  also calculates the cost). Only "requested" can be cancelled.

THE RULES OF THIS SERVICE
    * A rental lasts 7 days, counted from the day of dispatch.
    * A patient may have at most 3 active requests (requested or dispatched).
    * A patient cannot have two active requests for the same supply.
    * Critical-only supplies (e.g. oxygen) need a patient with a verified critical ID.
    * A request is only accepted while enough units are free.
    * Cost = daily fee x quantity x 7 days
            + Rs 200 emergency surcharge (priority "emergency" only)
            + Rs 150 per late day per unit (late sterilization fee).
    * A supply or patient with active requests cannot be deleted.

TESTING HELP
    Some endpoints accept an optional ?today=YYYY-MM-DD. It makes the server
    PRETEND that today is that date, so that you can test late returns and
    overdue requests without waiting 8 days.
"""
import json
import os
from datetime import date, timedelta
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

app = FastAPI(
    title="HealthAid Emergency Medical Dispatch API",
    description="A complete example project: supplies, patients, aid requests, "
                "triage logs, two roles, rules and data saved in JSON files.",
    version="1.0",
)

# =====================================================================
# SECTION 1 - SETTINGS
# Rules that may change live in ONE place, as named constants.
# To change the rental period you edit one line, not ten.
# =====================================================================
MAX_ACTIVE_REQUESTS = 3               # active requests one patient may have
RENTAL_DAYS = 7                       # how long a supply may be kept
LATE_STERILIZATION_FEE_PER_DAY = 150  # rupees per late day, per unit
EMERGENCY_SURCHARGE = 200             # rupees, once, for priority "emergency"
MAX_STOCK_PER_SUPPLY = 100            # upper limit for total_stock

ALLOWED_MOVES = {
    "requested": ["dispatched", "cancelled"],
    "dispatched": [],
    "returned": [],
    "cancelled": [],
}

ACTIVE_STATUSES = ("requested", "dispatched")

# =====================================================================
# SECTION 2 - STORAGE (file handling, as in the last class)
# One JSON file per kind of data. The same two helper functions
# (load_data and save_data) serve all four files.
# =====================================================================

# HEALTHAID_DATA is an optional setting used only for testing; by default the
# files sit next to this program, wherever the server is started from.
DATA_FOLDER = os.environ.get("HEALTHAID_DATA", os.path.dirname(os.path.abspath(__file__)))
SUPPLIES_FILE = os.path.join(DATA_FOLDER, "supplies.json")
PATIENTS_FILE = os.path.join(DATA_FOLDER, "patients.json")
REQUESTS_FILE = os.path.join(DATA_FOLDER, "requests.json")
TRIAGE_FILE = os.path.join(DATA_FOLDER, "triage_logs.json")

# What the service contains on the very first start.
STARTER_SUPPLIES = [
    {"id": 1, "name": "Oxygen Concentrator 5L", "category": "oxygen", "daily_fee": 250, "total_stock": 3, "critical_only": True},
    {"id": 2, "name": "Foldable Wheelchair", "category": "equipment", "daily_fee": 100, "total_stock": 5, "critical_only": False},
    {"id": 3, "name": "Portable Nebulizer", "category": "equipment", "daily_fee": 80, "total_stock": 4, "critical_only": False},
    {"id": 4, "name": "Trauma First-Aid Kit", "category": "kit", "daily_fee": 50, "total_stock": 10, "critical_only": False},
]
STARTER_PATIENTS = [
    {"id": 1, "name": "Aarav Sharma", "phone": "9876543210", "blood_group": "O+", "has_critical_id": True},
    {"id": 2, "name": "Priya Nair", "phone": "9123456789", "blood_group": "B+", "has_critical_id": False},
]
# An aid request looks like this (dates are saved as text, "2026-11-20"):
#   {"id": 1, "patient_id": 1, "supply_id": 2, "quantity": 1, "priority": "normal",
#    "status": "dispatched", "requested_on": "2026-11-07", "dispatched_on": "2026-11-08",
#    "due_on": "2026-11-15", "returned_on": None, "total_cost": 0}
# dispatched_on, due_on and returned_on are None until that step has happened.
# total_cost stays 0 until the supply is returned.


def save_data(path, data):
    """Write a whole list into a JSON file (replacing what was there)."""
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=False)


def load_data(path, starter):
    """Read a list from a JSON file. If the file does not exist yet, create it
    from `starter` (a copy, so that the starter list itself never changes)."""
    if not os.path.exists(path):
        starting_list = []
        for item in starter:
            starting_list.append(dict(item))
        save_data(path, starting_list)
        return starting_list
    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


# Load everything ONCE when the server starts. From now on these four lists
# are the working copy; every change is also saved to its file.
supplies = load_data(SUPPLIES_FILE, STARTER_SUPPLIES)
patients = load_data(PATIENTS_FILE, STARTER_PATIENTS)
requests_data = load_data(REQUESTS_FILE, [])
triage_logs = load_data(TRIAGE_FILE, [])


# =====================================================================
# SECTION 3 - MODELS (Pydantic)
# "In" models describe what a caller SENDS. "Out" models describe what we
# send BACK. FastAPI checks both automatically.
# =====================================================================
SupplyCategory = Literal["equipment", "kit", "oxygen"]
BloodGroup = Literal["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
PriorityType = Literal["normal", "emergency"]
RequestStatus = Literal["requested", "dispatched", "returned", "cancelled"]


class SupplyIn(BaseModel):
    """What the dispatcher sends to add a supply."""
    name: str = Field(min_length=2, max_length=80, examples=["Pulse Oximeter"])
    category: SupplyCategory = Field(examples=["equipment"])
    daily_fee: int = Field(ge=0, le=10000, examples=[40])
    total_stock: int = Field(default=1, ge=1, le=MAX_STOCK_PER_SUPPLY, examples=[6])
    critical_only: bool = False


class SupplyUpdate(BaseModel):
    """What the dispatcher may send to change SOME fields of a supply (PATCH)."""
    name: str | None = Field(default=None, min_length=2, max_length=80)
    daily_fee: int | None = Field(default=None, ge=0, le=10000)
    total_stock: int | None = Field(default=None, ge=1, le=MAX_STOCK_PER_SUPPLY)
    critical_only: bool | None = None


class RestockIn(BaseModel):
    """How many new units arrived."""
    added_units: int = Field(ge=1, le=50, examples=[5])


class SupplyOut(BaseModel):
    """A supply as we send it back. available_stock is CALCULATED, not stored."""
    id: int
    name: str
    category: SupplyCategory
    daily_fee: int
    total_stock: int
    available_stock: int
    critical_only: bool


class PatientIn(BaseModel):
    """What the dispatcher sends to register a patient."""
    name: str = Field(min_length=2, max_length=60, examples=["Rohan Das"])
    # pattern= is a REGULAR EXPRESSION: here "exactly 10 digits".
    phone: str = Field(pattern=r"^\d{10}$", examples=["9988776655"])
    blood_group: BloodGroup = Field(examples=["A+"])
    has_critical_id: bool = False


class PatientUpdate(BaseModel):
    """What the dispatcher may change on a patient (PATCH)."""
    phone: str | None = Field(default=None, pattern=r"^\d{10}$")
    blood_group: BloodGroup | None = None


class PatientOut(PatientIn):
    id: int


class AidRequestIn(BaseModel):
    """What a caller sends to ask for a supply."""
    patient_id: int = Field(gt=0, examples=[1])
    supply_id: int = Field(gt=0, examples=[2])
    quantity: int = Field(default=1, ge=1, le=3, examples=[1])
    priority: PriorityType = "normal"


class StatusUpdateIn(BaseModel):
    """The new status of a request."""
    status: RequestStatus = Field(examples=["dispatched"])


class AidRequestOut(BaseModel):
    id: int
    patient_id: int
    supply_id: int
    quantity: int
    priority: PriorityType
    status: RequestStatus
    requested_on: str
    dispatched_on: str | None = None
    due_on: str | None = None
    returned_on: str | None = None
    total_cost: int


class TriageLogIn(BaseModel):
    """What a dispatcher sends to record a triage assessment."""
    request_id: int = Field(gt=0, examples=[1])
    responder_name: str = Field(min_length=2, max_length=60, examples=["Dr. Kiran"])
    triage_level: int = Field(ge=1, le=5, examples=[3])   # 1 = mild ... 5 = critical
    notes: str = Field(min_length=5, max_length=200, examples=["Patient stable, breathing aided"])


class TriageLogOut(TriageLogIn):
    id: int
    logged_on: str


# =====================================================================
# SECTION 4 - HELPER FUNCTIONS
# Small functions that the endpoints share. Writing each idea ONCE keeps
# the endpoints short and the rules consistent.
# =====================================================================
def check_role(x_role, allowed):
    """Stop the request unless the X-Role header is one of the `allowed` roles."""
    if x_role not in ("patient", "dispatcher"):
        raise HTTPException(status_code=401,
                            detail="Send the header X-Role with the value patient or dispatcher")
    if x_role not in allowed:
        raise HTTPException(status_code=403,
                            detail="The role '" + x_role + "' is not allowed to do this")


def find_supply(supply_id):
    """Return the supply with this id, or stop with 404."""
    for supply in supplies:
        if supply["id"] == supply_id:
            return supply
    raise HTTPException(status_code=404, detail="Supply " + str(supply_id) + " not found")


def find_patient(patient_id):
    """Return the patient with this id, or stop with 404."""
    for patient in patients:
        if patient["id"] == patient_id:
            return patient
    raise HTTPException(status_code=404, detail="Patient " + str(patient_id) + " not found")


def find_request(request_id):
    """Return the request with this id, or stop with 404."""
    for req in requests_data:
        if req["id"] == request_id:
            return req
    raise HTTPException(status_code=404, detail="Aid request " + str(request_id) + " not found")


def find_triage_log(log_id):
    """Return the triage log with this id, or stop with 404."""
    for log in triage_logs:
        if log["id"] == log_id:
            return log
    raise HTTPException(status_code=404, detail="Triage log " + str(log_id) + " not found")


def next_id(items):
    """The next free id for a list of dictionaries: highest id + 1."""
    return max([item["id"] for item in items], default=0) + 1


def active_units_of_supply(supply_id):
    """Units of a supply held by active requests (requested or dispatched)."""
    used = 0
    for req in requests_data:
        if req["supply_id"] == supply_id and req["status"] in ACTIVE_STATUSES:
            used = used + req["quantity"]
    return used


def active_requests_of_patient(patient_id):
    """How many active requests this patient holds right now."""
    count = 0
    for req in requests_data:
        if req["patient_id"] == patient_id and req["status"] in ACTIVE_STATUSES:
            count = count + 1
    return count


def supply_view(supply):
    """A supply plus its calculated available_stock (the stored supply is unchanged)."""
    view = dict(supply)
    available = supply["total_stock"] - active_units_of_supply(supply["id"])
    if available < 0:
        available = 0
    view["available_stock"] = available
    return view


def pick_today(today):
    """Today's date, unless the caller asked us to pretend it is another day."""
    if today is None:
        return date.today()
    return today


def calculate_cost(req, supply, returned_on):
    """Rental + emergency surcharge + late fee. Called when a supply is returned."""
    rental = supply["daily_fee"] * req["quantity"] * RENTAL_DAYS
    surcharge = EMERGENCY_SURCHARGE if req["priority"] == "emergency" else 0
    late_days = (returned_on - date.fromisoformat(req["due_on"])).days
    if late_days < 0:
        late_days = 0
    late_fee = late_days * LATE_STERILIZATION_FEE_PER_DAY * req["quantity"]
    return rental + surcharge + late_fee


# =====================================================================
# SECTION 5 - ENDPOINTS (27 Total)
# Each endpoint: (1) check the role, (2) check the rules, (3) change the
# data, (4) SAVE, (5) reply.
# =====================================================================

# --- MEMBER 1 (5 Endpoints): Health, Stats, and Supply Read/Create ---
@app.get("/health", tags=["system"], summary="Is the server alive?")
def health():
    return {"status": "ok"}


@app.get("/stats", tags=["system"], summary="Service report (dispatcher)")
def stats(today: date | None = None, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    now = pick_today(today)

    pending = 0
    active_dispatches = 0
    overdue = 0
    revenue = 0
    for req in requests_data:
        if req["status"] == "requested":
            pending = pending + 1
        if req["status"] == "dispatched":
            active_dispatches = active_dispatches + 1
            if date.fromisoformat(req["due_on"]) < now:
                overdue = overdue + 1
        if req["status"] == "returned":
            revenue = revenue + req["total_cost"]

    return {
        "total_supplies": len(supplies),
        "total_patients": len(patients),
        "pending_requests": pending,
        "active_dispatches": active_dispatches,
        "overdue_requests": overdue,
        "total_revenue_collected": revenue,
    }


@app.get("/supplies", response_model=list[SupplyOut], tags=["supplies"], summary="List supplies")
def list_supplies(category: SupplyCategory | None = None, only_available: bool = False):
    result = []
    for supply in supplies:
        if category is not None and supply["category"] != category:
            continue
        view = supply_view(supply)
        if only_available and view["available_stock"] == 0:
            continue
        result.append(view)
    return result


@app.get("/supplies/{supply_id}", response_model=SupplyOut, tags=["supplies"], summary="Get one supply")
def get_supply(supply_id: int):
    return supply_view(find_supply(supply_id))


@app.post("/supplies", status_code=201, response_model=SupplyOut, tags=["supplies"],
          summary="Add a supply (dispatcher)")
def add_supply(body: SupplyIn, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    for supply in supplies:
        if supply["name"].lower() == body.name.lower() and supply["category"] == body.category:
            raise HTTPException(status_code=409, detail="This supply already exists")
    supply = {
        "id": next_id(supplies),
        "name": body.name,
        "category": body.category,
        "daily_fee": body.daily_fee,
        "total_stock": body.total_stock,
        "critical_only": body.critical_only,
    }
    supplies.append(supply)
    save_data(SUPPLIES_FILE, supplies)
    return supply_view(supply)


# --- MEMBER 2 (5 Endpoints): Supply Mutate, Patient Read/Create ---
@app.patch("/supplies/{supply_id}", response_model=SupplyOut, tags=["supplies"],
           summary="Change a supply (dispatcher)")
def update_supply(supply_id: int, body: SupplyUpdate, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    supply = find_supply(supply_id)
    changes = body.model_dump(exclude_none=True)
    if "name" in changes:
        for other in supplies:
            if other["id"] != supply_id and other["category"] == supply["category"] \
                    and other["name"].lower() == changes["name"].lower():
                raise HTTPException(status_code=409, detail="Another supply already has this name")
    if "total_stock" in changes and changes["total_stock"] < active_units_of_supply(supply_id):
        raise HTTPException(status_code=409, detail="Cannot reduce stock below the units on active requests")
    for key, value in changes.items():
        supply[key] = value
    save_data(SUPPLIES_FILE, supplies)
    return supply_view(supply)


@app.delete("/supplies/{supply_id}", status_code=204, tags=["supplies"],
            summary="Delete a supply (dispatcher)")
def delete_supply(supply_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    supply = find_supply(supply_id)
    if active_units_of_supply(supply_id) > 0:
        raise HTTPException(status_code=409, detail="Cannot delete a supply that is on an active request")
    supplies.remove(supply)
    save_data(SUPPLIES_FILE, supplies)


@app.post("/patients", status_code=201, response_model=PatientOut, tags=["patients"],
          summary="Register a patient (dispatcher)")
def add_patient(body: PatientIn, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    for patient in patients:
        if patient["phone"] == body.phone:
            raise HTTPException(status_code=409, detail="This phone number is already registered")
    patient = {
        "id": next_id(patients),
        "name": body.name,
        "phone": body.phone,
        "blood_group": body.blood_group,
        "has_critical_id": body.has_critical_id,
    }
    patients.append(patient)
    save_data(PATIENTS_FILE, patients)
    return patient


@app.get("/patients", response_model=list[PatientOut], tags=["patients"],
         summary="List patients (dispatcher)")
def list_patients(blood_group: BloodGroup | None = None, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    if blood_group is not None:
        return [patient for patient in patients if patient["blood_group"] == blood_group]
    return patients


@app.get("/patients/{patient_id}", response_model=PatientOut, tags=["patients"],
         summary="Get one patient")
def get_patient(patient_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["patient", "dispatcher"])
    return find_patient(patient_id)


# --- MEMBER 3 (5 Endpoints): Patient Mutate, Request Create/Read ---
@app.patch("/patients/{patient_id}", response_model=PatientOut, tags=["patients"],
           summary="Change a patient's phone or blood group (dispatcher)")
def update_patient(patient_id: int, body: PatientUpdate, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    patient = find_patient(patient_id)
    changes = body.model_dump(exclude_none=True)
    if "phone" in changes:
        for other in patients:
            if other["phone"] == changes["phone"] and other["id"] != patient_id:
                raise HTTPException(status_code=409, detail="This phone number belongs to another patient")
    for key, value in changes.items():
        patient[key] = value
    save_data(PATIENTS_FILE, patients)
    return patient


@app.delete("/patients/{patient_id}", status_code=204, tags=["patients"],
            summary="Delete a patient (dispatcher)")
def delete_patient(patient_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    patient = find_patient(patient_id)
    if active_requests_of_patient(patient_id) > 0:
        raise HTTPException(status_code=409, detail="Cannot delete a patient with active requests")
    patients.remove(patient)
    save_data(PATIENTS_FILE, patients)


@app.post("/requests", status_code=201, response_model=AidRequestOut, tags=["requests"],
          summary="Ask for a supply")
def create_request(body: AidRequestIn, today: date | None = None,
                   x_role: str | None = Header(default=None)):
    check_role(x_role, ["patient", "dispatcher"])
    patient = find_patient(body.patient_id)
    supply = find_supply(body.supply_id)
    requested = pick_today(today)

    if active_requests_of_patient(body.patient_id) >= MAX_ACTIVE_REQUESTS:
        raise HTTPException(status_code=409,
                            detail="A patient may have at most " + str(MAX_ACTIVE_REQUESTS) + " active requests")
    for req in requests_data:
        if req["patient_id"] == body.patient_id and req["supply_id"] == body.supply_id \
                and req["status"] in ACTIVE_STATUSES:
            raise HTTPException(status_code=409, detail="This patient already has an active request for this supply")
    if supply["critical_only"] and not patient["has_critical_id"]:
        raise HTTPException(status_code=409, detail="This supply needs a verified critical ID")
    if body.quantity > supply_view(supply)["available_stock"]:
        raise HTTPException(status_code=409, detail="Not enough units available")

    req = {
        "id": next_id(requests_data),
        "patient_id": body.patient_id,
        "supply_id": body.supply_id,
        "quantity": body.quantity,
        "priority": body.priority,
        "status": "requested",
        "requested_on": requested.isoformat(),
        "dispatched_on": None,
        "due_on": None,
        "returned_on": None,
        "total_cost": 0,
    }
    requests_data.append(req)
    save_data(REQUESTS_FILE, requests_data)
    return req


@app.get("/patients/{patient_id}/requests", response_model=list[AidRequestOut], tags=["patients"],
         summary="All requests of one patient")
def patient_requests(patient_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["patient", "dispatcher"])
    find_patient(patient_id)
    result = []
    for req in requests_data:
        if req["patient_id"] == patient_id:
            result.append(req)
    return result


@app.get("/requests/{request_id}", response_model=AidRequestOut, tags=["requests"],
         summary="Get one request")
def get_request(request_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["patient", "dispatcher"])
    return find_request(request_id)


# --- MEMBER 4 (4 Endpoints): Request Status, Returns, Restock, Supply History ---
@app.patch("/requests/{request_id}/status", response_model=AidRequestOut, tags=["requests"],
           summary="Dispatch or cancel a request")
def update_request_status(request_id: int, body: StatusUpdateIn, today: date | None = None,
                          x_role: str | None = Header(default=None)):
    check_role(x_role, ["patient", "dispatcher"])
    if x_role == "patient" and body.status != "cancelled":
        raise HTTPException(status_code=403, detail="Patients can only cancel a request")
    req = find_request(request_id)
    if body.status == "returned":
        raise HTTPException(status_code=409, detail="Use POST /requests/{id}/return to return a supply")
    if body.status not in ALLOWED_MOVES[req["status"]]:
        raise HTTPException(status_code=409,
                            detail="Cannot move a request from " + req["status"] + " to " + body.status)
    if body.status == "dispatched":
        dispatched = pick_today(today)
        if dispatched < date.fromisoformat(req["requested_on"]):
            raise HTTPException(status_code=400, detail="Dispatch date cannot be before the request date")
        req["dispatched_on"] = dispatched.isoformat()
        req["due_on"] = (dispatched + timedelta(days=RENTAL_DAYS)).isoformat()
    req["status"] = body.status
    save_data(REQUESTS_FILE, requests_data)
    return req


@app.post("/requests/{request_id}/return", response_model=AidRequestOut, tags=["requests"],
          summary="Return a dispatched supply and get the cost (dispatcher)")
def return_request(request_id: int, today: date | None = None,
                   x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    req = find_request(request_id)
    if req["status"] != "dispatched":
        raise HTTPException(status_code=409, detail="Only a dispatched request can be returned")
    returned = pick_today(today)
    if returned < date.fromisoformat(req["dispatched_on"]):
        raise HTTPException(status_code=400, detail="Return date cannot be before the dispatch date")
    supply = find_supply(req["supply_id"])
    req["status"] = "returned"
    req["returned_on"] = returned.isoformat()
    req["total_cost"] = calculate_cost(req, supply, returned)
    save_data(REQUESTS_FILE, requests_data)
    return req


@app.post("/supplies/{supply_id}/restock", response_model=SupplyOut, tags=["supplies"],
          summary="Add new units to a supply (dispatcher)")
def restock_supply(supply_id: int, body: RestockIn, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    supply = find_supply(supply_id)
    if supply["total_stock"] + body.added_units > MAX_STOCK_PER_SUPPLY:
        raise HTTPException(status_code=409,
                            detail="Total stock cannot exceed " + str(MAX_STOCK_PER_SUPPLY))
    supply["total_stock"] = supply["total_stock"] + body.added_units
    save_data(SUPPLIES_FILE, supplies)
    return supply_view(supply)


@app.get("/supplies/{supply_id}/requests", response_model=list[AidRequestOut], tags=["supplies"],
         summary="All requests for one supply (dispatcher)")
def supply_requests(supply_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    find_supply(supply_id)
    result = []
    for req in requests_data:
        if req["supply_id"] == supply_id:
            result.append(req)
    return result


# --- MEMBER 5 (4 Endpoints): Request Delete, Critical Verify, Request List, Add Log ---
@app.delete("/requests/{request_id}", status_code=204, tags=["requests"],
            summary="Delete a request that is still only 'requested' (dispatcher)")
def delete_request(request_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    req = find_request(request_id)
    if req["status"] != "requested":
        raise HTTPException(status_code=409, detail="Only a request in 'requested' state can be deleted")
    requests_data.remove(req)
    save_data(REQUESTS_FILE, requests_data)


@app.post("/patients/{patient_id}/verify-critical", response_model=PatientOut, tags=["patients"],
          summary="Mark a patient's critical ID as verified (dispatcher)")
def verify_critical_patient(patient_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    patient = find_patient(patient_id)
    patient["has_critical_id"] = True
    save_data(PATIENTS_FILE, patients)
    return patient


@app.get("/requests", response_model=list[AidRequestOut], tags=["requests"],
         summary="List all requests (dispatcher)")
def list_requests(status: RequestStatus | None = None, priority: PriorityType | None = None,
                  x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    result = []
    for req in requests_data:
        if status is not None and req["status"] != status:
            continue
        if priority is not None and req["priority"] != priority:
            continue
        result.append(req)
    return result


@app.post("/triage-logs", status_code=201, response_model=TriageLogOut, tags=["triage logs"],
          summary="Record a triage assessment (dispatcher)")
def add_triage_log(body: TriageLogIn, today: date | None = None,
                   x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    req = find_request(body.request_id)
    if req["status"] in ("requested", "cancelled"):
        raise HTTPException(status_code=409, detail="Triage logs only go on dispatched or returned requests")
    for log in triage_logs:
        if log["request_id"] == body.request_id:
            raise HTTPException(status_code=409, detail="This request already has a triage log")
    logged = pick_today(today)
    log = {
        "id": next_id(triage_logs),
        "request_id": body.request_id,
        "responder_name": body.responder_name,
        "triage_level": body.triage_level,
        "notes": body.notes,
        "logged_on": logged.isoformat(),
    }
    triage_logs.append(log)
    save_data(TRIAGE_FILE, triage_logs)
    return log


# --- MEMBER 6 (4 Endpoints): Triage Log Reads and Deletes ---
@app.get("/triage-logs", response_model=list[TriageLogOut], tags=["triage logs"],
         summary="List triage logs (dispatcher)")
def list_triage_logs(triage_level: int | None = Query(default=None, ge=1, le=5),
                     x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    if triage_level is not None:
        return [log for log in triage_logs if log["triage_level"] == triage_level]
    return triage_logs


@app.get("/triage-logs/{log_id}", response_model=TriageLogOut, tags=["triage logs"],
         summary="Get one triage log (dispatcher)")
def get_triage_log(log_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    return find_triage_log(log_id)


@app.get("/requests/{request_id}/triage-logs", response_model=list[TriageLogOut],
         tags=["triage logs"], summary="Triage logs of one request (dispatcher)")
def request_triage_logs(request_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    find_request(request_id)
    result = []
    for log in triage_logs:
        if log["request_id"] == request_id:
            result.append(log)
    return result


@app.delete("/triage-logs/{log_id}", status_code=204, tags=["triage logs"],
            summary="Delete a triage log (dispatcher)")
def delete_triage_log(log_id: int, x_role: str | None = Header(default=None)):
    check_role(x_role, ["dispatcher"])
    log = find_triage_log(log_id)
    if log["triage_level"] == 5:
        raise HTTPException(status_code=409, detail="Critical (level 5) triage logs cannot be deleted")
    triage_logs.remove(log)
    save_data(TRIAGE_FILE, triage_logs)
