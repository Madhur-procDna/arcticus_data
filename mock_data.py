"""
Takeda DB — Dummy Data Populator
=================================
Table 1: rep_activity       — All columns from flat file source
Table 2: hcp_call_plan      — tak_cust_id, hcp_name, tier, territory_cd,
                               territory_name, planned_calls, priority (Y/N)

Join key: tak_cust_id (every ID in hcp_call_plan EXISTS in rep_activity)
Rows: 10,000
DB: PostgreSQL
"""

import psycopg2
from psycopg2.extras import execute_values
import random
import string
from datetime import date, timedelta

# ─────────────────────────────────────────
#  DB CONFIG
# ─────────────────────────────────────────
DB_CONFIG = {
    "host":     "smartpp-dev.cm6vbnnsye5g.us-east-1.rds.amazonaws.com",
    "port":     5432,
    "database": "takeda_new_db",
    "user":     "postgres",
    "password": "Proc#1234",   # <- set your password here or via PGPASSWORD env var
}

TOTAL_ROWS = 10_000

# ─────────────────────────────────────────
#  REFERENCE DATA
# ─────────────────────────────────────────
SPECIALTIES = [
    ("GAST", "GASTROENTEROLOGY"),
    ("INTM", "INTERNAL MEDICINE"),
    ("RGNR", "REGISTERED NURSE"),
    ("RHUM", "RHEUMATOLOGY"),
    ("PEDS", "PEDIATRICS"),
    ("SURG", "SURGERY"),
    ("ONCO", "ONCOLOGY"),
    ("NEPH", "NEPHROLOGY"),
]
TITLES = [
    "Medical Doctor", "Registered Nurse",
    "Nurse Practitioner", "Physician Assistant", "Doctor of Osteopathy",
]
SEGMENTS   = [None, "HIGH UC, HIGH CD", "HIGH UC", "HIGH CD",
              "NON-ENTYVIO USER", "MODERATE UC", "BALANCED"]
IND_LEANS  = [None, "UC", "CD", "BALANCED"]
ROA_PREFS  = [None, "IV", "SC", "IV & SC"]

# (territory_cd, territory_name, district_id, district_name, region_id, region_name)
TERRITORIES = [
    ("NYC-01",  "NEW YORK, NY",      "DS101", "NORTHEAST",     "RS501", "EAST"),
    ("LAX-02",  "LOS ANGELES, CA",   "DS202", "PACIFIC",       "RS601", "WEST"),
    ("CHI-03",  "CHICAGO, IL",       "DS301", "GREAT LAKES",   "RS201", "EAST"),
    ("HOU-04",  "HOUSTON, TX",       "DS402", "SOUTHWEST",     "RS101", "WEST"),
    ("ATL-05",  "ATLANTA, GA",       "DS501", "SOUTHEAST",     "RS301", "EAST"),
    ("DEN-06",  "DENVER, CO",        "DS601", "MOUNTAIN",      "RS401", "WEST"),
    ("BOS-07",  "BOSTON, MA",        "DS701", "NORTHEAST",     "RS501", "EAST"),
    ("PHX-08",  "PHOENIX, AZ",       "DS801", "DESERT",        "RS102", "WEST"),
    ("MEM-09",  "MEMPHIS, TN",       "DS407", "DELTA",         "RS102", "CENTRAL"),
    ("NOL-10",  "NEW ORLEANS, LA",   "DS414", "SOUTH CENTRAL", "RS103", "WEST"),
]

INTERACTION_TYPES = [
    "F2F_CALL", "PRESCRIBER CALL", "NON_PRESCRIBER_CALL",
    "PROVIDER_CALL_ATTEMPT", "IENGAGE_CALL", "Phone HCP",
    "In office HCP", "In office HCP with Meal",
    "Engage Meeting HCP", "Engage Meeting HCP w/ meal",
    "Literature Drop Only", "Mail", "No attendees",
]
INDICATIONS  = ["UC/CD", "UC", "CD", "IBD"]
ROA_VALUES   = ["IV/PEN", "IV", "PEN", "SC"]
PERIOD_TYPES = ["CR6M", "M1", "M2"]
PLAN_TYPES   = ["Non-planned", "Planned", "High Priority"]
STATES       = ["NY","CA","IL","TX","GA","CO","MA","AZ","TN","LA",
                "FL","OH","PA","NC","WA"]
CITIES       = ["New York","Los Angeles","Chicago","Houston","Atlanta",
                "Denver","Boston","Phoenix","Memphis","New Orleans"]
EMP_TYPES    = ["REP", "MSL", "KAM"]
NDC_TYPES    = [None, "Brand", "Generic"]

HCP_NAMES = [
    "Dr. James Wilson",   "Dr. Sarah Chen",      "Dr. Michael Torres",
    "Dr. Emily Patel",    "Dr. Robert Kim",       "Dr. Lisa Johnson",
    "Dr. David Nguyen",   "Dr. Maria Garcia",     "Dr. John Smith",
    "Dr. Anna Williams",  "Dr. Chris Brown",      "Dr. Rachel Davis",
    "Dr. Kevin Lee",      "Dr. Michelle Martin",  "Dr. Thomas Anderson",
    "Dr. Jennifer White", "Dr. Daniel Harris",    "Dr. Amanda Clark",
    "Dr. Brian Lewis",    "Dr. Stephanie Walker",
]

# ─────────────────────────────────────────
#  HELPERS
# ─────────────────────────────────────────
def rand_tak_id():
    return "TAK" + "".join(random.choices(string.digits, k=10))

def maybe(value, null_prob=0.2):
    return None if random.random() < null_prob else value

def rand_date(start=(2024,1,1), end=(2026,3,17)):
    s = date(*start)
    e = date(*end)
    return s + timedelta(days=random.randint(0, (e - s).days))

def rand_address():
    streets = ["MAIN ST","OAK AVE","MAPLE DR","LAKE RD","PARK BLVD",
               "ELM ST","CEDAR LN","PINE WAY","RIVER RD","HILL DR"]
    return f"{random.randint(100,9999)} {random.choice(streets)}"

def rand_org_id():
    return "TAK" + "".join(random.choices(string.digits, k=10))

# ─────────────────────────────────────────
#  DDL
# ─────────────────────────────────────────
CREATE_REP_ACTIVITY = """
CREATE TABLE IF NOT EXISTS rep_activity (
    takeda_customer_id               TEXT PRIMARY KEY,
    cust_npi_id                      TEXT,
    cust_full_name                   TEXT,
    cust_title                       TEXT,
    hcp_decile                       INT,
    hcp_segment                      TEXT,
    indication_lean                  TEXT,
    roa_preference                   TEXT,
    pen_aspiring_writer              TEXT,
    pen_writer                       TEXT,
    cust_pdrp_flag                   TEXT,
    cust_address                     TEXT,
    cust_city                        TEXT,
    cust_state                       TEXT,
    cust_zip_code                    TEXT,
    cust_specialty_code              TEXT,
    cust_specialty_desc              TEXT,
    cust_outlet_id                   TEXT,
    cust_outlet_name                 TEXT,
    cust_outlet_address              TEXT,
    cust_outlet_city                 TEXT,
    cust_outlet_state_code           TEXT,
    cust_outlet_zip_code             TEXT,
    cust_parent_1_id                 TEXT,
    cust_parent_1_org_name           TEXT,
    cust_parent_1_address            TEXT,
    cust_parent_1_city               TEXT,
    cust_parent_1_state_code         TEXT,
    cust_parent_1_zip_code           TEXT,
    cust_parent_2_id                 TEXT,
    cust_parent_2_org_name           TEXT,
    cust_parent_2_address            TEXT,
    cust_parent_2_city               TEXT,
    cust_parent_2_state_code         TEXT,
    cust_parent_2_zip_code           TEXT,
    academic_flag                    TEXT,
    kam_account                      TEXT,
    takeda_territory_id              TEXT,
    takeda_territory_name            TEXT,
    emp_type                         TEXT,
    rep_id                           TEXT,
    rep_name                         TEXT,
    rep_team                         TEXT,
    red_team_sso_login_id            TEXT,
    purple_team_sso_login_id         TEXT,
    kam_sso_login_id                 TEXT,
    takeda_district_id               TEXT,
    takeda_district_name             TEXT,
    dist_sso_login_id                TEXT,
    takeda_region_id                 TEXT,
    takeda_region_name               TEXT,
    reg_sso_login_id                 TEXT,
    ho_sso_login_id                  TEXT,
    brand_name                       TEXT,
    market_name                      TEXT,
    cust_typ                         TEXT,
    period_type                      TEXT,
    ndc_code                         TEXT,
    ndc_type                         TEXT,
    data_source                      TEXT,
    target_flag                      TEXT,
    interaction_type                 TEXT,
    total_planned_calls              INT,
    initial_planned_calls            INT,
    call_plan_type_territory         TEXT,
    call_plan_type_territory_comb    TEXT,
    call_plan_type_district          TEXT,
    call_plan_type_region            TEXT,
    call_plan_type_nation            TEXT,
    no_of_calls                      INT,
    no_of_anc_calls                  INT,
    no_of_calls_tot                  INT,
    call_attainment                  NUMERIC(6,2),
    reach                            INT,
    frequency                        NUMERIC(6,2),
    hcp_reach                        INT,
    target_hcps                      INT,
    email_activity_date              DATE,
    email_sent                       INT,
    email_open                       INT,
    email_clicked                    INT,
    samples_distributed              INT,
    last_called_by                   TEXT,
    last_called_date                 DATE,
    no_of_days_from_last_interaction INT,
    roa                              TEXT,
    indication                       TEXT,
    hcp_added                        TEXT,
    hcp_recommended                  TEXT,
    hcp_dropped                      TEXT,
    hcp_non_planned                  TEXT,
    refresh_date                     DATE,
    period_start_date                DATE,
    period_end_date                  DATE,
    tot                              TEXT,
    active_days                      INT,
    created_at                       TIMESTAMPTZ DEFAULT NOW()
);
"""

CREATE_HCP_CALL_PLAN = """
CREATE TABLE IF NOT EXISTS hcp_call_plan (
    id              SERIAL  PRIMARY KEY,
    tak_cust_id     TEXT    NOT NULL REFERENCES rep_activity(takeda_customer_id),
    hcp_name        TEXT,
    tier            INT,
    territory_cd    TEXT,
    territory_name  TEXT,
    planned_calls   INT,
    priority        TEXT CHECK (priority IN ('Y','N')),
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
"""

CREATE_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_ra_territory   ON rep_activity(takeda_territory_id);
CREATE INDEX IF NOT EXISTS idx_ra_target      ON rep_activity(target_flag);
CREATE INDEX IF NOT EXISTS idx_ra_interaction ON rep_activity(interaction_type);
CREATE INDEX IF NOT EXISTS idx_hcp_tak_cust   ON hcp_call_plan(tak_cust_id);
CREATE INDEX IF NOT EXISTS idx_hcp_territory  ON hcp_call_plan(territory_cd);
CREATE INDEX IF NOT EXISTS idx_hcp_priority   ON hcp_call_plan(priority);
"""

# ─────────────────────────────────────────
#  ROW GENERATORS
# ─────────────────────────────────────────
def make_rep_activity_row(tak_id):
    spec_code, spec_desc = random.choice(SPECIALTIES)
    terr = random.choice(TERRITORIES)
    terr_cd, terr_name, dist_id, dist_name, reg_id, reg_name = terr
    city  = random.choice(CITIES)
    state = random.choice(STATES)

    planned  = maybe(random.randint(1, 20), 0.25)
    initial  = maybe(random.randint(1, 20), 0.25)
    actual   = random.randint(0, 15)
    anc      = maybe(random.randint(0, 5), 0.3)
    tot_c    = (actual or 0) + (anc or 0)
    attain   = round(actual / planned, 2) if planned else None
    reach    = maybe(random.randint(1, max(actual, 1)), 0.3)
    freq     = maybe(round(random.uniform(0.5, 5.0), 2), 0.3)

    period_start = date(random.choice([2024, 2025]), random.choice([1,4,7,10]), 1)
    period_end   = period_start + timedelta(days=random.choice([28, 90, 180]))
    last_called  = maybe(rand_date((2025,1,1),(2026,3,17)), 0.25)
    days_since   = maybe(random.randint(1, 180), 0.25)
    email_date   = maybe(rand_date((2025,1,1),(2026,3,17)), 0.4)
    rep_id       = maybe(f"REP{random.randint(1000,9999)}", 0.1)
    rep_name     = maybe(random.choice(HCP_NAMES).replace("Dr. ","Rep "), 0.1)
    plan_type    = random.choice(PLAN_TYPES)

    return (
        tak_id,
        maybe("".join(random.choices(string.digits, k=10)), 0.1),
        random.choice(HCP_NAMES),
        random.choice(TITLES),
        maybe(random.randint(1,10), 0.3),
        maybe(random.choice(SEGMENTS), 0.2),
        maybe(random.choice(IND_LEANS), 0.25),
        maybe(random.choice(ROA_PREFS), 0.25),
        maybe(random.choice(["Y"," "]), 0.4),
        maybe(random.choice(["Y"," "]), 0.4),
        maybe(random.choice(["TRUE","FALSE"]), 0.15),
        rand_address(),
        city, state,
        maybe(str(random.randint(10000,99999)), 0.15),
        spec_code, spec_desc,
        maybe(rand_org_id(), 0.5),
        maybe(f"CLINIC {random.randint(1,999)}", 0.5),
        maybe(rand_address(), 0.5),
        maybe(city, 0.5),
        maybe(state, 0.5),
        maybe(str(random.randint(10000,99999)), 0.5),
        maybe(rand_org_id(), 0.4),
        maybe(f"HEALTH SYSTEM {random.randint(1,50)}", 0.4),
        maybe(rand_address(), 0.4),
        maybe(city, 0.4),
        maybe(state, 0.4),
        maybe(str(random.randint(10000,99999)), 0.4),
        maybe(rand_org_id(), 0.5),
        maybe(f"MEDICAL GROUP {random.randint(1,50)}", 0.5),
        maybe(rand_address(), 0.5),
        maybe(city, 0.5),
        maybe(state, 0.5),
        maybe(str(random.randint(10000,99999)), 0.5),
        maybe(random.choice(["Y","N"]), 0.3),
        maybe(random.choice(["Y","N"]), 0.3),
        terr_cd, terr_name,
        random.choice(EMP_TYPES),
        rep_id, rep_name,
        maybe(random.choice(["COMBINED","RED","PURPLE"]), 0.1),
        None, None, None,           # sso logins
        dist_id, dist_name, None,
        reg_id, reg_name, None, None,
        "ENTYVIO", "INFLAMMATORY BOWEL DISEASE",
        maybe("HCP", 0.05),
        random.choice(PERIOD_TYPES),
        maybe(f"NDC{random.randint(10000,99999)}", 0.6),
        maybe(random.choice(NDC_TYPES), 0.4),
        maybe("IENGAGE_CALL", 0.2),
        maybe(random.choice(["Y","N"]), 0.2),
        random.choice(INTERACTION_TYPES),
        planned, initial,
        plan_type,
        maybe(plan_type, 0.2),
        maybe(plan_type, 0.2),
        maybe(plan_type, 0.2),
        maybe(plan_type, 0.2),
        actual, anc,
        tot_c if tot_c > 0 else None,
        attain, reach, freq,
        maybe(random.randint(1,100), 0.4),
        maybe(random.randint(1,50), 0.4),
        email_date,
        maybe(random.randint(0,50), 0.3),
        maybe(random.randint(0,30), 0.3),
        maybe(random.randint(0,10), 0.3),
        maybe(random.randint(0,5), 0.4),
        maybe(rep_name, 0.3),
        last_called, days_since,
        random.choice(ROA_VALUES),
        random.choice(INDICATIONS),
        maybe(random.choice(["Y","N"]), 0.5),
        maybe(random.choice(["Y","N"]), 0.5),
        maybe(random.choice(["Y","N"]), 0.5),
        maybe(random.choice(["Y","N"]), 0.5),
        date(2026, 3, 23),
        period_start, period_end,
        None,
        maybe(random.randint(1,180), 0.4),
    )


def make_hcp_call_plan_row(tak_id, ra_row):
    # Pull matching values from the rep_activity row
    # Positions (0-indexed): 2=cust_full_name, 4=hcp_decile,
    #   37=takeda_territory_id, 38=takeda_territory_name, 62=total_planned_calls
    return (
        tak_id,
        ra_row[2],   # hcp_name
        ra_row[4],   # tier (hcp_decile)
        ra_row[37],  # territory_cd
        ra_row[38],  # territory_name
        ra_row[62],  # planned_calls (total_planned_calls)
        random.choice(["Y", "N"]),
    )


# ─────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────
def main():
    print("Connecting to PostgreSQL...")
    conn = psycopg2.connect(**DB_CONFIG)
    conn.autocommit = False
    cur = conn.cursor()

    print("Creating tables and indexes...")
    cur.execute(CREATE_REP_ACTIVITY)
    cur.execute(CREATE_HCP_CALL_PLAN)
    cur.execute(CREATE_INDEXES)
    conn.commit()
    print("Done.")

    # Unique TAK IDs
    print(f"Generating {TOTAL_ROWS} unique TAK IDs...")
    tak_id_set = set()
    while len(tak_id_set) < TOTAL_ROWS:
        tak_id_set.add(rand_tak_id())
    tak_ids = list(tak_id_set)

    # Build all rows first so we can cross-reference
    print("Building row data...")
    ra_rows = [make_rep_activity_row(tid) for tid in tak_ids]
    cp_rows = [make_hcp_call_plan_row(tak_ids[i], ra_rows[i])
               for i in range(len(tak_ids))]

    # ── Insert Table 1: rep_activity ─────────────────────
    print("Inserting rep_activity (Table 1)...")
    execute_values(
        cur,
        """INSERT INTO rep_activity (
            takeda_customer_id, cust_npi_id, cust_full_name, cust_title,
            hcp_decile, hcp_segment, indication_lean, roa_preference,
            pen_aspiring_writer, pen_writer, cust_pdrp_flag,
            cust_address, cust_city, cust_state, cust_zip_code,
            cust_specialty_code, cust_specialty_desc,
            cust_outlet_id, cust_outlet_name, cust_outlet_address,
            cust_outlet_city, cust_outlet_state_code, cust_outlet_zip_code,
            cust_parent_1_id, cust_parent_1_org_name, cust_parent_1_address,
            cust_parent_1_city, cust_parent_1_state_code, cust_parent_1_zip_code,
            cust_parent_2_id, cust_parent_2_org_name, cust_parent_2_address,
            cust_parent_2_city, cust_parent_2_state_code, cust_parent_2_zip_code,
            academic_flag, kam_account,
            takeda_territory_id, takeda_territory_name, emp_type,
            rep_id, rep_name, rep_team,
            red_team_sso_login_id, purple_team_sso_login_id, kam_sso_login_id,
            takeda_district_id, takeda_district_name, dist_sso_login_id,
            takeda_region_id, takeda_region_name, reg_sso_login_id, ho_sso_login_id,
            brand_name, market_name, cust_typ, period_type,
            ndc_code, ndc_type, data_source, target_flag, interaction_type,
            total_planned_calls, initial_planned_calls,
            call_plan_type_territory, call_plan_type_territory_comb,
            call_plan_type_district, call_plan_type_region, call_plan_type_nation,
            no_of_calls, no_of_anc_calls, no_of_calls_tot,
            call_attainment, reach, frequency, hcp_reach, target_hcps,
            email_activity_date, email_sent, email_open, email_clicked,
            samples_distributed, last_called_by, last_called_date,
            no_of_days_from_last_interaction, roa, indication,
            hcp_added, hcp_recommended, hcp_dropped, hcp_non_planned,
            refresh_date, period_start_date, period_end_date, tot, active_days
        ) VALUES %s
        ON CONFLICT (takeda_customer_id) DO NOTHING""",
        ra_rows,
        page_size=500
    )
    conn.commit()
    print(f"Inserted {len(ra_rows)} rows into rep_activity.")

    # ── Insert Table 2: hcp_call_plan ────────────────────
    print("Inserting hcp_call_plan (Table 2)...")
    execute_values(
        cur,
        """INSERT INTO hcp_call_plan
            (tak_cust_id, hcp_name, tier, territory_cd,
             territory_name, planned_calls, priority)
           VALUES %s""",
        cp_rows,
        page_size=500
    )
    conn.commit()
    print(f"Inserted {len(cp_rows)} rows into hcp_call_plan.")

    # ── Verification ─────────────────────────────────────
    cur.execute("SELECT COUNT(*) FROM rep_activity")
    print(f"\nrep_activity count:         {cur.fetchone()[0]}")
    cur.execute("SELECT COUNT(*) FROM hcp_call_plan")
    print(f"hcp_call_plan count:        {cur.fetchone()[0]}")

    cur.execute("""
        SELECT COUNT(*) FROM hcp_call_plan c
        WHERE NOT EXISTS (
            SELECT 1 FROM rep_activity r
            WHERE r.takeda_customer_id = c.tak_cust_id
        )
    """)
    print(f"Orphan rows (must be 0):    {cur.fetchone()[0]}")

    # Sample join
    cur.execute("""
        SELECT c.tak_cust_id, c.hcp_name, c.tier,
               c.territory_cd, c.territory_name,
               c.planned_calls, c.priority
        FROM hcp_call_plan c
        JOIN rep_activity r ON r.takeda_customer_id = c.tak_cust_id
        LIMIT 5
    """)
    print("\nSample (tak_cust_id | hcp | tier | terr_cd | terr_name | planned | priority):")
    for row in cur.fetchall():
        print("  " + " | ".join(str(v) if v is not None else "NULL" for v in row))

    cur.close()
    conn.close()
    print("\nAll done.")

if __name__ == "__main__":
    main()