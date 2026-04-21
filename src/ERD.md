# 🗺️ Synthea Enhanced Schema — Entity Relationship Diagram (ERD)

> **Schema Version:** 1.1 | **April 2026**
> **20 Objects:** 18 Core Tables + 2 Derived Views
> **Database:** `synthea_db` (PostgreSQL)

---

## 📐 ERD — Mermaid Diagram

```mermaid
erDiagram

    patients {
        UUID Id PK
        DATE BIRTHDATE
        DATE DEATHDATE
        VARCHAR SSN
        VARCHAR FIRST
        VARCHAR LAST
        VARCHAR RACE
        VARCHAR ETHNICITY
        CHAR GENDER
        VARCHAR BIRTHPLACE
        VARCHAR ADDRESS
        VARCHAR CITY
        VARCHAR STATE
        VARCHAR ZIP
        NUMERIC LAT
        NUMERIC LON
        NUMERIC HEALTHCARE_EXPENSES
        NUMERIC HEALTHCARE_COVERAGE
    }

    organizations {
        UUID Id PK
        VARCHAR NAME
        VARCHAR ADDRESS
        VARCHAR CITY
        VARCHAR STATE
        VARCHAR ZIP
        NUMERIC LAT
        NUMERIC LON
        VARCHAR PHONE
        NUMERIC REVENUE
        INTEGER UTILIZATION
    }

    providers {
        UUID Id PK
        UUID ORGANIZATION FK
        VARCHAR NAME
        CHAR GENDER
        VARCHAR SPECIALITY
        VARCHAR ADDRESS
        VARCHAR CITY
        VARCHAR STATE
        VARCHAR ZIP
        NUMERIC LAT
        NUMERIC LON
        INTEGER UTILIZATION
    }

    payers {
        UUID Id PK
        VARCHAR NAME
        VARCHAR ADDRESS
        VARCHAR CITY
        VARCHAR STATE_HEADQUARTERED
        VARCHAR ZIP
        VARCHAR PHONE
        NUMERIC AMOUNT_COVERED
        NUMERIC AMOUNT_UNCOVERED
        NUMERIC REVENUE
        INTEGER COVERED_ENCOUNTERS
        INTEGER UNCOVERED_ENCOUNTERS
        INTEGER COVERED_MEDICATIONS
        INTEGER UNCOVERED_MEDICATIONS
        INTEGER COVERED_PROCEDURES
        INTEGER UNCOVERED_PROCEDURES
        INTEGER COVERED_IMMUNIZATIONS
        INTEGER UNCOVERED_IMMUNIZATIONS
        INTEGER UNIQUE_CUSTOMERS
        NUMERIC QOLS_AVG
        INTEGER MEMBER_MONTHS
    }

    encounters {
        UUID Id PK
        TIMESTAMP START
        TIMESTAMP STOP
        UUID PATIENT FK
        UUID ORGANIZATION FK
        UUID PROVIDER FK
        UUID PAYER FK
        VARCHAR ENCOUNTERCLASS
        VARCHAR CODE
        VARCHAR DESCRIPTION
        NUMERIC BASE_ENCOUNTER_COST
        NUMERIC TOTAL_CLAIM_COST
        NUMERIC PAYER_COVERAGE
        VARCHAR REASONCODE
        VARCHAR REASONDESCRIPTION
    }

    claims {
        UUID Id PK
        UUID PATIENT FK
        UUID PROVIDER FK
        UUID PRIMARYPAYER FK
        UUID SECONDARYPAYER FK
        UUID ENCOUNTER_ID FK
        INTEGER DEPARTMENT
        VARCHAR DIAGNOSIS1
        VARCHAR DIAGNOSIS2
        VARCHAR DIAGNOSIS3
        VARCHAR DIAGNOSIS4
        VARCHAR DIAGNOSIS5
        VARCHAR DIAGNOSIS6
        VARCHAR DIAGNOSIS7
        VARCHAR DIAGNOSIS8
        UUID REFERREDID
        UUID SUPERVISINGID
        UUID SERVICING_PROVIDER
        UUID ORGANIZATIONID FK
        VARCHAR CLAIMID
        DATE CURRENTILLNESSDATE
        DATE SERVICEDATE
        UUID SUPERVISINGPROVIDERID
        VARCHAR STATUS1
        VARCHAR STATUS2
        NUMERIC OUTSTANDING1
        NUMERIC OUTSTANDING2
        DATE LASTBILLEDDATE1
        DATE LASTBILLEDDATE2
        INTEGER HEALTHCARECLAIMTYPEID1
        INTEGER HEALTHCARECLAIMTYPEID2
    }

    claims_transactions {
        UUID ID PK
        UUID CLAIMID FK
        INTEGER CHARGEID
        UUID PATIENTID FK
        VARCHAR TYPE
        NUMERIC AMOUNT
        VARCHAR METHOD
        DATE FROMDATE
        DATE TODATE
        UUID PLACEOFSERVICE FK
        VARCHAR PROCEDURECODE
        VARCHAR MODIFIER1
        VARCHAR MODIFIER2
        INTEGER DIAGNOSISREF1
        INTEGER DIAGNOSISREF2
        INTEGER DIAGNOSISREF3
        INTEGER DIAGNOSISREF4
        INTEGER UNITS
        INTEGER DEPARTMENTID
        TEXT NOTES
        NUMERIC UNITAMOUNT
        INTEGER TRANSFEROUTID
        VARCHAR TRANSFERTYPE
        NUMERIC PAYMENTS
        NUMERIC ADJUSTMENTS
        NUMERIC TRANSFERS
        NUMERIC OUTSTANDING
        UUID APPOINTMENTID
        TEXT LINENOTE
        UUID PATIENTINSURANCEID
        INTEGER FEESCHEDULEID
        UUID PROVIDERID FK
        UUID SUPERVISINGPROVIDERID
    }

    conditions {
        DATE START
        DATE STOP
        UUID PATIENT FK
        UUID ENCOUNTER FK
        VARCHAR CODE
        VARCHAR DESCRIPTION
    }

    medications {
        DATE START
        DATE STOP
        UUID PATIENT FK
        UUID PAYER FK
        UUID ENCOUNTER FK
        VARCHAR CODE
        VARCHAR DESCRIPTION
        NUMERIC BASE_COST
        NUMERIC PAYER_COVERAGE
        INTEGER DISPENSES
        NUMERIC TOTALCOST
        VARCHAR REASONCODE
        VARCHAR REASONDESCRIPTION
    }

    observations {
        DATE DATE
        UUID PATIENT FK
        UUID ENCOUNTER FK
        VARCHAR CATEGORY
        VARCHAR CODE
        VARCHAR DESCRIPTION
        VARCHAR VALUE
        VARCHAR UNITS
        VARCHAR TYPE
    }

    procedures {
        TIMESTAMP START
        TIMESTAMP STOP
        UUID PATIENT FK
        UUID ENCOUNTER FK
        VARCHAR CODE
        VARCHAR DESCRIPTION
        NUMERIC BASE_COST
        VARCHAR REASONCODE
        VARCHAR REASONDESCRIPTION
    }

    allergies {
        DATE START
        DATE STOP
        UUID PATIENT FK
        UUID ENCOUNTER FK
        VARCHAR CODE
        VARCHAR SYSTEM
        VARCHAR DESCRIPTION
        VARCHAR TYPE
        VARCHAR CATEGORY
        VARCHAR REACTION1
        VARCHAR DESCRIPTION1
        VARCHAR SEVERITY1
        VARCHAR REACTION2
        VARCHAR DESCRIPTION2
        VARCHAR SEVERITY2
    }

    immunizations {
        DATE DATE
        UUID PATIENT FK
        UUID ENCOUNTER FK
        INTEGER CODE
        VARCHAR DESCRIPTION
        NUMERIC BASE_COST
    }

    careplans {
        UUID Id PK
        DATE START
        DATE STOP
        UUID PATIENT FK
        UUID ENCOUNTER FK
        VARCHAR CODE
        VARCHAR DESCRIPTION
        VARCHAR REASONCODE
        VARCHAR REASONDESCRIPTION
    }

    devices {
        DATE START
        DATE STOP
        UUID PATIENT FK
        UUID ENCOUNTER FK
        VARCHAR CODE
        VARCHAR DESCRIPTION
        VARCHAR UDI
    }

    supplies {
        DATE DATE
        UUID PATIENT FK
        UUID ENCOUNTER FK
        VARCHAR CODE
        VARCHAR DESCRIPTION
        INTEGER QUANTITY
    }

    imaging_studies {
        UUID Id PK
        DATE DATE
        UUID PATIENT FK
        UUID ENCOUNTER FK
        VARCHAR SERIES_UID
        VARCHAR BODYSITE_CODE
        VARCHAR BODYSITE_DESCRIPTION
        VARCHAR MODALITY_CODE
        VARCHAR MODALITY_DESCRIPTION
        VARCHAR INSTANCE_UID
        VARCHAR SOP_CODE
        VARCHAR SOP_DESCRIPTION
        VARCHAR PROCEDURECODE
    }

    payer_transitions {
        UUID PATIENT FK
        VARCHAR MEMBERID
        INTEGER START_YEAR
        INTEGER END_YEAR
        UUID PAYER FK
        UUID SECONDARY_PAYER FK
        VARCHAR PLAN_OWNERSHIP
        VARCHAR OWNER_NAME
    }

    %% ─── RELATIONSHIPS ────────────────────────────────────────────────────────

    %% Provider hierarchy
    providers           }o--|| organizations      : "ORGANIZATION → Id"

    %% Encounter (central hub) — 4 required FKs
    encounters          }o--|| patients            : "PATIENT → Id"
    encounters          }o--|| organizations       : "ORGANIZATION → Id"
    encounters          }o--|| providers           : "PROVIDER → Id"
    encounters          }o--|| payers              : "PAYER → Id"

    %% Claims — 3 required + 3 nullable FKs
    claims              }o--|| patients            : "PATIENT → Id"
    claims              }o--|| providers           : "PROVIDER → Id"
    claims              }o--|| payers              : "PRIMARYPAYER → Id"
    claims              }o--o| payers              : "SECONDARYPAYER → Id (nullable)"
    claims              }o--o| encounters          : "ENCOUNTER_ID → Id (nullable)"
    claims              }o--o| organizations       : "ORGANIZATIONID → Id (nullable)"

    %% Claims transactions — 2 required + 2 nullable FKs
    claims_transactions }o--|| claims              : "CLAIMID → Id"
    claims_transactions }o--|| patients            : "PATIENTID → Id"
    claims_transactions }o--o| organizations       : "PLACEOFSERVICE → Id (nullable)"
    claims_transactions }o--o| providers           : "PROVIDERID → Id (nullable)"

    %% Clinical tables — Patient + Encounter (all required)
    conditions          }o--|| patients            : "PATIENT → Id"
    conditions          }o--|| encounters          : "ENCOUNTER → Id"

    medications         }o--|| patients            : "PATIENT → Id"
    medications         }o--|| encounters          : "ENCOUNTER → Id"
    medications         }o--|| payers              : "PAYER → Id"

    observations        }o--|| patients            : "PATIENT → Id"
    observations        }o--|| encounters          : "ENCOUNTER → Id"

    procedures          }o--|| patients            : "PATIENT → Id"
    procedures          }o--|| encounters          : "ENCOUNTER → Id"

    allergies           }o--|| patients            : "PATIENT → Id"
    allergies           }o--|| encounters          : "ENCOUNTER → Id"

    immunizations       }o--|| patients            : "PATIENT → Id"
    immunizations       }o--|| encounters          : "ENCOUNTER → Id"

    careplans           }o--|| patients            : "PATIENT → Id"
    careplans           }o--|| encounters          : "ENCOUNTER → Id"

    devices             }o--|| patients            : "PATIENT → Id"
    devices             }o--|| encounters          : "ENCOUNTER → Id"

    supplies            }o--|| patients            : "PATIENT → Id"
    supplies            }o--|| encounters          : "ENCOUNTER → Id"

    imaging_studies     }o--|| patients            : "PATIENT → Id"
    imaging_studies     }o--|| encounters          : "ENCOUNTER → Id"

    %% Payer transitions — 1 required + 1 nullable FK to payers
    payer_transitions   }o--|| patients            : "PATIENT → Id"
    payer_transitions   }o--|| payers              : "PAYER → Id"
    payer_transitions   }o--o| payers              : "SECONDARY_PAYER → Id (nullable)"
```

---

## 🔑 Primary Keys Summary

| Table | PK Column | Type | Notes |
|---|---|---|---|
| patients | Id | UUID | |
| organizations | Id | UUID | |
| providers | Id | UUID | |
| payers | Id | UUID | |
| encounters | Id | UUID | |
| claims | Id | UUID | |
| claims_transactions | ID | UUID | |
| careplans | Id | UUID | |
| imaging_studies | Id | UUID | |
| conditions | *(composite: PATIENT + START + CODE)* | — | No surrogate PK |
| medications | *(composite: PATIENT + START + CODE)* | — | No surrogate PK |
| observations | *(composite: PATIENT + DATE + CODE)* | — | No surrogate PK |
| procedures | *(composite: PATIENT + START + CODE)* | — | No surrogate PK |
| allergies | *(composite: PATIENT + CODE)* | — | No surrogate PK |
| immunizations | *(composite: PATIENT + DATE + CODE)* | — | No surrogate PK |
| devices | *(composite: PATIENT + START + CODE)* | — | No surrogate PK |
| supplies | *(composite: PATIENT + DATE + CODE)* | — | No surrogate PK |
| payer_transitions | *(composite: PATIENT + START_YEAR + PAYER)* | — | No surrogate PK |

---

## 🔗 Foreign Keys — Full Reference

### `providers`
| FK Column | References | Nullable |
|---|---|---|
| ORGANIZATION | organizations.Id | NOT NULL |

### `encounters` *(Central Hub)*
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| ORGANIZATION | organizations.Id | NOT NULL |
| PROVIDER | providers.Id | NOT NULL |
| PAYER | payers.Id | NOT NULL |

### `claims` ✅ *Enhanced*
| FK Column | References | Nullable | Notes |
|---|---|---|---|
| PATIENT | patients.Id | NOT NULL | |
| PROVIDER | providers.Id | NOT NULL | |
| PRIMARYPAYER | payers.Id | NOT NULL | |
| SECONDARYPAYER | payers.Id | nullable | Secondary insurance |
| **ENCOUNTER_ID** | **encounters.Id** | nullable | **Links financial → clinical** |
| ORGANIZATIONID | organizations.Id | nullable | Servicing facility |

> **Non-FK UUID columns in claims:** `REFERREDID`, `SUPERVISINGID`, `SERVICING_PROVIDER`, `SUPERVISINGPROVIDERID` — stored as UUID but no DB-level FK constraint.

### `claims_transactions`
| FK Column | References | Nullable |
|---|---|---|
| CLAIMID | claims.Id | NOT NULL |
| PATIENTID | patients.Id | NOT NULL |
| PLACEOFSERVICE | organizations.Id | nullable |
| PROVIDERID | providers.Id | nullable |

> **Non-FK UUID column:** `SUPERVISINGPROVIDERID` — stored as UUID but no DB-level FK constraint.

### `conditions`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| ENCOUNTER | encounters.Id | NOT NULL |

### `medications`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| PAYER | payers.Id | NOT NULL |
| ENCOUNTER | encounters.Id | NOT NULL |

### `observations`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| ENCOUNTER | encounters.Id | NOT NULL |

### `procedures`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| ENCOUNTER | encounters.Id | NOT NULL |

### `allergies`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| ENCOUNTER | encounters.Id | NOT NULL |

### `immunizations`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| ENCOUNTER | encounters.Id | NOT NULL |

### `careplans`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| ENCOUNTER | encounters.Id | NOT NULL |

### `devices`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| ENCOUNTER | encounters.Id | NOT NULL |

### `supplies`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| ENCOUNTER | encounters.Id | NOT NULL |

### `imaging_studies`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| ENCOUNTER | encounters.Id | NOT NULL |

### `payer_transitions`
| FK Column | References | Nullable |
|---|---|---|
| PATIENT | patients.Id | NOT NULL |
| PAYER | payers.Id | NOT NULL |
| SECONDARY_PAYER | payers.Id | nullable |

---

## 🗂️ Complete Column Reference

### `patients`
| Column | Type | Constraints |
|---|---|---|
| Id | UUID | PRIMARY KEY |
| BIRTHDATE | DATE | NOT NULL |
| DEATHDATE | DATE | |
| SSN | VARCHAR(11) | |
| FIRST | VARCHAR(100) | |
| LAST | VARCHAR(100) | |
| RACE | VARCHAR(50) | |
| ETHNICITY | VARCHAR(50) | |
| GENDER | CHAR(1) | |
| BIRTHPLACE | VARCHAR(255) | |
| ADDRESS | VARCHAR(255) | |
| CITY | VARCHAR(100) | |
| STATE | VARCHAR(50) | |
| ZIP | VARCHAR(10) | |
| LAT | NUMERIC(9,6) | |
| LON | NUMERIC(9,6) | |
| HEALTHCARE_EXPENSES | NUMERIC(14,2) | DEFAULT 0 |
| HEALTHCARE_COVERAGE | NUMERIC(14,2) | DEFAULT 0 |

### `organizations`
| Column | Type | Constraints |
|---|---|---|
| Id | UUID | PRIMARY KEY |
| NAME | VARCHAR(255) | |
| ADDRESS | VARCHAR(255) | |
| CITY | VARCHAR(100) | |
| STATE | VARCHAR(50) | |
| ZIP | VARCHAR(10) | |
| LAT | NUMERIC(9,6) | |
| LON | NUMERIC(9,6) | |
| PHONE | VARCHAR(20) | |
| REVENUE | NUMERIC(14,2) | |
| UTILIZATION | INTEGER | DEFAULT 0 |

### `providers`
| Column | Type | Constraints |
|---|---|---|
| Id | UUID | PRIMARY KEY |
| ORGANIZATION | UUID | NOT NULL FK → organizations.Id |
| NAME | VARCHAR(255) | |
| GENDER | CHAR(1) | |
| SPECIALITY | VARCHAR(100) | |
| ADDRESS | VARCHAR(255) | |
| CITY | VARCHAR(100) | |
| STATE | VARCHAR(50) | |
| ZIP | VARCHAR(10) | |
| LAT | NUMERIC(9,6) | |
| LON | NUMERIC(9,6) | |
| UTILIZATION | INTEGER | DEFAULT 0 |

### `payers`
| Column | Type | Constraints |
|---|---|---|
| Id | UUID | PRIMARY KEY |
| NAME | VARCHAR(255) | |
| ADDRESS | VARCHAR(255) | |
| CITY | VARCHAR(100) | |
| STATE_HEADQUARTERED | VARCHAR(50) | |
| ZIP | VARCHAR(10) | |
| PHONE | VARCHAR(20) | |
| AMOUNT_COVERED | NUMERIC(16,2) | DEFAULT 0 |
| AMOUNT_UNCOVERED | NUMERIC(16,2) | DEFAULT 0 |
| REVENUE | NUMERIC(16,2) | DEFAULT 0 |
| COVERED_ENCOUNTERS | INTEGER | DEFAULT 0 |
| UNCOVERED_ENCOUNTERS | INTEGER | DEFAULT 0 |
| COVERED_MEDICATIONS | INTEGER | DEFAULT 0 |
| UNCOVERED_MEDICATIONS | INTEGER | DEFAULT 0 |
| COVERED_PROCEDURES | INTEGER | DEFAULT 0 |
| UNCOVERED_PROCEDURES | INTEGER | DEFAULT 0 |
| COVERED_IMMUNIZATIONS | INTEGER | DEFAULT 0 |
| UNCOVERED_IMMUNIZATIONS | INTEGER | DEFAULT 0 |
| UNIQUE_CUSTOMERS | INTEGER | DEFAULT 0 |
| QOLS_AVG | NUMERIC(6,4) | |
| MEMBER_MONTHS | INTEGER | DEFAULT 0 |

### `encounters`
| Column | Type | Constraints |
|---|---|---|
| Id | UUID | PRIMARY KEY |
| START | TIMESTAMP | NOT NULL |
| STOP | TIMESTAMP | |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| ORGANIZATION | UUID | NOT NULL FK → organizations.Id |
| PROVIDER | UUID | NOT NULL FK → providers.Id |
| PAYER | UUID | NOT NULL FK → payers.Id |
| ENCOUNTERCLASS | VARCHAR(50) | ambulatory/inpatient/emergency/urgentcare/wellness/outpatient |
| CODE | VARCHAR(20) | SNOMED-CT code |
| DESCRIPTION | VARCHAR(255) | |
| BASE_ENCOUNTER_COST | NUMERIC(10,2) | |
| TOTAL_CLAIM_COST | NUMERIC(10,2) | |
| PAYER_COVERAGE | NUMERIC(10,2) | |
| REASONCODE | VARCHAR(20) | |
| REASONDESCRIPTION | VARCHAR(255) | |

### `claims` *(Enhanced)*
| Column | Type | Constraints |
|---|---|---|
| Id | UUID | PRIMARY KEY |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| PROVIDER | UUID | NOT NULL FK → providers.Id |
| PRIMARYPAYER | UUID | NOT NULL FK → payers.Id |
| SECONDARYPAYER | UUID | nullable FK → payers.Id |
| ENCOUNTER_ID | UUID | nullable FK → encounters.Id |
| DEPARTMENT | INTEGER | |
| DIAGNOSIS1–8 | VARCHAR(20) | ICD-10 codes |
| REFERREDID | UUID | no FK constraint |
| SUPERVISINGID | UUID | no FK constraint |
| SERVICING_PROVIDER | UUID | no FK constraint |
| ORGANIZATIONID | UUID | nullable FK → organizations.Id |
| CLAIMID | VARCHAR(50) | external claim reference string |
| CURRENTILLNESSDATE | DATE | |
| SERVICEDATE | DATE | |
| SUPERVISINGPROVIDERID | UUID | no FK constraint |
| STATUS1 | VARCHAR(20) | |
| STATUS2 | VARCHAR(20) | |
| OUTSTANDING1 | NUMERIC(10,2) | |
| OUTSTANDING2 | NUMERIC(10,2) | |
| LASTBILLEDDATE1 | DATE | |
| LASTBILLEDDATE2 | DATE | |
| HEALTHCARECLAIMTYPEID1 | INTEGER | |
| HEALTHCARECLAIMTYPEID2 | INTEGER | |

### `claims_transactions`
| Column | Type | Constraints |
|---|---|---|
| ID | UUID | PRIMARY KEY |
| CLAIMID | UUID | NOT NULL FK → claims.Id |
| CHARGEID | INTEGER | |
| PATIENTID | UUID | NOT NULL FK → patients.Id |
| TYPE | VARCHAR(50) | CHARGE/PAYMENT/ADJUSTMENT/TRANSFER |
| AMOUNT | NUMERIC(10,2) | |
| METHOD | VARCHAR(50) | CASH/CHECK/CC/INSURANCE |
| FROMDATE | DATE | |
| TODATE | DATE | |
| PLACEOFSERVICE | UUID | nullable FK → organizations.Id |
| PROCEDURECODE | VARCHAR(20) | CPT code |
| MODIFIER1 | VARCHAR(10) | |
| MODIFIER2 | VARCHAR(10) | |
| DIAGNOSISREF1 | INTEGER | pointer to DIAGNOSIS# on claim |
| DIAGNOSISREF2 | INTEGER | |
| DIAGNOSISREF3 | INTEGER | |
| DIAGNOSISREF4 | INTEGER | |
| UNITS | INTEGER | |
| DEPARTMENTID | INTEGER | |
| NOTES | TEXT | |
| UNITAMOUNT | NUMERIC(10,2) | |
| TRANSFEROUTID | INTEGER | |
| TRANSFERTYPE | VARCHAR(20) | |
| PAYMENTS | NUMERIC(10,2) | |
| ADJUSTMENTS | NUMERIC(10,2) | |
| TRANSFERS | NUMERIC(10,2) | |
| OUTSTANDING | NUMERIC(10,2) | |
| APPOINTMENTID | UUID | no FK constraint |
| LINENOTE | TEXT | |
| PATIENTINSURANCEID | UUID | no FK constraint |
| FEESCHEDULEID | INTEGER | |
| PROVIDERID | UUID | nullable FK → providers.Id |
| SUPERVISINGPROVIDERID | UUID | no FK constraint |

### `conditions`
| Column | Type | Constraints |
|---|---|---|
| START | DATE | NOT NULL |
| STOP | DATE | |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| ENCOUNTER | UUID | NOT NULL FK → encounters.Id |
| CODE | VARCHAR(20) | SNOMED-CT |
| DESCRIPTION | VARCHAR(255) | |

### `medications`
| Column | Type | Constraints |
|---|---|---|
| START | DATE | NOT NULL |
| STOP | DATE | |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| PAYER | UUID | NOT NULL FK → payers.Id |
| ENCOUNTER | UUID | NOT NULL FK → encounters.Id |
| CODE | VARCHAR(20) | RxNorm |
| DESCRIPTION | VARCHAR(255) | |
| BASE_COST | NUMERIC(10,2) | |
| PAYER_COVERAGE | NUMERIC(10,2) | |
| DISPENSES | INTEGER | |
| TOTALCOST | NUMERIC(10,2) | |
| REASONCODE | VARCHAR(20) | |
| REASONDESCRIPTION | VARCHAR(255) | |

### `observations`
| Column | Type | Constraints |
|---|---|---|
| DATE | DATE | NOT NULL |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| ENCOUNTER | UUID | NOT NULL FK → encounters.Id |
| CATEGORY | VARCHAR(50) | vital-signs/laboratory/survey |
| CODE | VARCHAR(20) | LOINC code |
| DESCRIPTION | VARCHAR(255) | |
| VALUE | VARCHAR(255) | |
| UNITS | VARCHAR(50) | |
| TYPE | VARCHAR(20) | numeric/text/date |

### `procedures`
| Column | Type | Constraints |
|---|---|---|
| START | TIMESTAMP | NOT NULL |
| STOP | TIMESTAMP | |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| ENCOUNTER | UUID | NOT NULL FK → encounters.Id |
| CODE | VARCHAR(20) | SNOMED-CT |
| DESCRIPTION | VARCHAR(255) | |
| BASE_COST | NUMERIC(10,2) | |
| REASONCODE | VARCHAR(20) | |
| REASONDESCRIPTION | VARCHAR(255) | |

### `allergies`
| Column | Type | Constraints |
|---|---|---|
| START | DATE | NOT NULL |
| STOP | DATE | |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| ENCOUNTER | UUID | NOT NULL FK → encounters.Id |
| CODE | VARCHAR(20) | SNOMED-CT |
| SYSTEM | VARCHAR(20) | SNOMED-CT/RxNorm |
| DESCRIPTION | VARCHAR(255) | |
| TYPE | VARCHAR(50) | allergy/intolerance |
| CATEGORY | VARCHAR(50) | medication/food/environment |
| REACTION1 | VARCHAR(20) | SNOMED-CT reaction code |
| DESCRIPTION1 | VARCHAR(255) | reaction description |
| SEVERITY1 | VARCHAR(20) | MILD/MODERATE/SEVERE |
| REACTION2 | VARCHAR(20) | secondary reaction code |
| DESCRIPTION2 | VARCHAR(255) | secondary reaction description |
| SEVERITY2 | VARCHAR(20) | |

### `immunizations`
| Column | Type | Constraints |
|---|---|---|
| DATE | DATE | NOT NULL |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| ENCOUNTER | UUID | NOT NULL FK → encounters.Id |
| CODE | INTEGER | CVX vaccine code |
| DESCRIPTION | VARCHAR(255) | |
| BASE_COST | NUMERIC(10,2) | |

### `careplans`
| Column | Type | Constraints |
|---|---|---|
| Id | UUID | PRIMARY KEY |
| START | DATE | NOT NULL |
| STOP | DATE | |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| ENCOUNTER | UUID | NOT NULL FK → encounters.Id |
| CODE | VARCHAR(20) | SNOMED-CT |
| DESCRIPTION | VARCHAR(255) | |
| REASONCODE | VARCHAR(20) | |
| REASONDESCRIPTION | VARCHAR(255) | |

### `devices`
| Column | Type | Constraints |
|---|---|---|
| START | DATE | NOT NULL |
| STOP | DATE | |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| ENCOUNTER | UUID | NOT NULL FK → encounters.Id |
| CODE | VARCHAR(20) | SNOMED-CT |
| DESCRIPTION | VARCHAR(255) | |
| UDI | VARCHAR(100) | FDA Unique Device Identifier |

### `supplies`
| Column | Type | Constraints |
|---|---|---|
| DATE | DATE | NOT NULL |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| ENCOUNTER | UUID | NOT NULL FK → encounters.Id |
| CODE | VARCHAR(20) | SNOMED-CT |
| DESCRIPTION | VARCHAR(255) | |
| QUANTITY | INTEGER | |

### `imaging_studies`
| Column | Type | Constraints |
|---|---|---|
| Id | UUID | PRIMARY KEY |
| DATE | DATE | NOT NULL |
| PATIENT | UUID | NOT NULL FK → patients.Id |
| ENCOUNTER | UUID | NOT NULL FK → encounters.Id |
| SERIES_UID | VARCHAR(100) | DICOM Series UID |
| BODYSITE_CODE | VARCHAR(20) | SNOMED-CT |
| BODYSITE_DESCRIPTION | VARCHAR(255) | |
| MODALITY_CODE | VARCHAR(10) | XRAY/CT/MR/US |
| MODALITY_DESCRIPTION | VARCHAR(100) | |
| INSTANCE_UID | VARCHAR(100) | DICOM Instance UID |
| SOP_CODE | VARCHAR(50) | DICOM SOP Class |
| SOP_DESCRIPTION | VARCHAR(255) | |
| PROCEDURECODE | VARCHAR(20) | SNOMED-CT procedure |

### `payer_transitions`
| Column | Type | Constraints |
|---|---|---|
| PATIENT | UUID | NOT NULL FK → patients.Id |
| MEMBERID | VARCHAR(50) | payer member ID |
| START_YEAR | INTEGER | |
| END_YEAR | INTEGER | |
| PAYER | UUID | NOT NULL FK → payers.Id |
| SECONDARY_PAYER | UUID | nullable FK → payers.Id |
| PLAN_OWNERSHIP | VARCHAR(20) | Self/Employer/Government/Medicare/Medicaid |
| OWNER_NAME | VARCHAR(255) | |

---

## 📊 Database Indexes

| Index Name | Table | Column(s) | Purpose |
|---|---|---|---|
| idx_enc_patient | encounters | PATIENT | Fast patient encounter lookup |
| idx_enc_payer | encounters | PAYER | Payer encounter aggregation |
| idx_enc_start | encounters | START | Time-range encounter queries |
| idx_claims_patient | claims | PATIENT | Patient claim lookup |
| idx_claims_encounter | claims | ENCOUNTER_ID | Claim→Encounter join |
| idx_ct_claim | claims_transactions | CLAIMID | Transaction→Claim join |
| idx_cond_patient | conditions | PATIENT | Patient condition history |
| idx_cond_encounter | conditions | ENCOUNTER | Encounter condition list |
| idx_med_patient | medications | PATIENT | Patient medication history |
| idx_med_encounter | medications | ENCOUNTER | Encounter medication list |
| idx_obs_patient | observations | PATIENT | Patient observation history |
| idx_obs_encounter | observations | ENCOUNTER | Encounter observation list |
| idx_proc_patient | procedures | PATIENT | Patient procedure history |
| idx_proc_encounter | procedures | ENCOUNTER | Encounter procedure list |
| idx_allergy_patient | allergies | PATIENT | Patient allergy profile |
| idx_immun_patient | immunizations | PATIENT | Patient immunization record |

---

## 🏗️ Join Patterns (SQL Reference)

> All column names are case-sensitive and double-quoted in PostgreSQL.

### Full Clinical + Financial Query
```sql
-- Costs per patient encounter with diagnosis and payer context
SELECT
    p."FIRST", p."LAST",
    e."START", e."ENCOUNTERCLASS",
    c."DIAGNOSIS1",
    e."TOTAL_CLAIM_COST",
    e."PAYER_COVERAGE",
    (e."TOTAL_CLAIM_COST" - e."PAYER_COVERAGE") AS patient_oop,
    py."NAME" AS payer_name
FROM patients p
JOIN encounters e   ON e."PATIENT"       = p."Id"
JOIN claims c       ON c."ENCOUNTER_ID"  = e."Id"
JOIN payers py      ON py."Id"           = c."PRIMARYPAYER"
ORDER BY e."START" DESC;
```

### Conditions + Medications per Encounter
```sql
SELECT
    e."Id"              AS encounter_id,
    e."START",
    e."ENCOUNTERCLASS",
    cond."DESCRIPTION"  AS condition,
    med."DESCRIPTION"   AS medication,
    med."TOTALCOST"
FROM encounters e
LEFT JOIN conditions  cond ON cond."ENCOUNTER" = e."Id"
LEFT JOIN medications med  ON med."ENCOUNTER"  = e."Id"
WHERE e."PATIENT" = '<patient_uuid>';
```

### Financial Chain: Claims → Transactions
```sql
SELECT
    cl."Id"          AS claim_id,
    cl."ENCOUNTER_ID",
    cl."DIAGNOSIS1",
    ct."TYPE",
    ct."AMOUNT",
    ct."PAYMENTS",
    ct."ADJUSTMENTS",
    ct."OUTSTANDING"
FROM claims cl
JOIN claims_transactions ct ON ct."CLAIMID" = cl."Id"
WHERE cl."PATIENT" = '<patient_uuid>';
```

### Provider + Organization Utilization
```sql
SELECT
    pr."NAME"         AS provider_name,
    pr."SPECIALITY",
    o."NAME"          AS organization_name,
    COUNT(e."Id")     AS encounter_count,
    SUM(e."TOTAL_CLAIM_COST") AS total_billed
FROM providers pr
JOIN organizations o  ON o."Id"         = pr."ORGANIZATION"
JOIN encounters e     ON e."PROVIDER"   = pr."Id"
GROUP BY pr."Id", pr."NAME", pr."SPECIALITY", o."NAME"
ORDER BY total_billed DESC;
```

### Patient Payer History + Secondary Coverage
```sql
SELECT
    p."FIRST", p."LAST",
    pt."START_YEAR", pt."END_YEAR",
    py1."NAME"  AS primary_payer,
    py2."NAME"  AS secondary_payer,
    pt."PLAN_OWNERSHIP"
FROM patients p
JOIN payer_transitions pt ON pt."PATIENT"         = p."Id"
JOIN payers py1            ON py1."Id"             = pt."PAYER"
LEFT JOIN payers py2       ON py2."Id"             = pt."SECONDARY_PAYER"
ORDER BY p."LAST", pt."START_YEAR";
```

### All Clinical Events for an Encounter
```sql
-- Union of all clinical activity linked to one encounter
SELECT 'condition'   AS type, "CODE", "DESCRIPTION", "START"::TEXT AS dt FROM conditions   WHERE "ENCOUNTER" = '<enc_uuid>'
UNION ALL
SELECT 'medication'  AS type, "CODE", "DESCRIPTION", "START"::TEXT        FROM medications  WHERE "ENCOUNTER" = '<enc_uuid>'
UNION ALL
SELECT 'procedure'   AS type, "CODE", "DESCRIPTION", "START"::TEXT        FROM procedures   WHERE "ENCOUNTER" = '<enc_uuid>'
UNION ALL
SELECT 'observation' AS type, "CODE", "DESCRIPTION", "DATE"::TEXT         FROM observations WHERE "ENCOUNTER" = '<enc_uuid>'
UNION ALL
SELECT 'allergy'     AS type, "CODE", "DESCRIPTION", "START"::TEXT        FROM allergies    WHERE "ENCOUNTER" = '<enc_uuid>'
UNION ALL
SELECT 'immunization'AS type, "CODE"::TEXT, "DESCRIPTION", "DATE"::TEXT   FROM immunizations WHERE "ENCOUNTER" = '<enc_uuid>'
ORDER BY dt;
```

### Payer Coverage Analysis
```sql
SELECT
    py."NAME"                     AS payer,
    COUNT(DISTINCT e."PATIENT")   AS unique_patients,
    COUNT(e."Id")                 AS total_encounters,
    SUM(e."TOTAL_CLAIM_COST")     AS total_billed,
    SUM(e."PAYER_COVERAGE")       AS total_covered,
    ROUND(
        100.0 * SUM(e."PAYER_COVERAGE") / NULLIF(SUM(e."TOTAL_CLAIM_COST"), 0),
        2
    )                             AS coverage_pct
FROM payers py
JOIN encounters e ON e."PAYER" = py."Id"
GROUP BY py."Id", py."NAME"
ORDER BY total_billed DESC;
```

---

## 📊 Derived Views

### `patient_expenses`
```sql
CREATE OR REPLACE VIEW patient_expenses AS
SELECT
    e."PATIENT",
    e."PAYER",
    SUM(e."TOTAL_CLAIM_COST")                      AS total_claim_cost,
    SUM(e."PAYER_COVERAGE")                        AS payer_coverage,
    SUM(e."TOTAL_CLAIM_COST" - e."PAYER_COVERAGE") AS patient_oop,
    COUNT(e."Id")                                  AS encounter_count
FROM encounters e
GROUP BY e."PATIENT", e."PAYER";
```

**Use:** Aggregate out-of-pocket spending and encounter frequency per patient per payer. Join to `patients` on `PATIENT` and to `payers` on `PAYER`.

### `encounter_costs`
```sql
CREATE OR REPLACE VIEW encounter_costs AS
SELECT
    e."Id"             AS encounter,
    e."PATIENT",
    e."ENCOUNTERCLASS" AS encounter_class,
    e."START",
    e."TOTAL_CLAIM_COST",
    e."PAYER_COVERAGE",
    COUNT(ct."ID")                  AS transaction_count,
    COALESCE(SUM(ct."PAYMENTS"), 0) AS total_payments
FROM encounters e
LEFT JOIN claims cl             ON cl."ENCOUNTER_ID" = e."Id"
LEFT JOIN claims_transactions ct ON ct."CLAIMID"      = cl."Id"
GROUP BY e."Id", e."PATIENT", e."ENCOUNTERCLASS",
         e."START", e."TOTAL_CLAIM_COST", e."PAYER_COVERAGE";
```

**Use:** Per-encounter billing summary linking encounter metadata to claim transaction roll-ups.

---

## 🔄 Table Dependency Order (for INSERT / Truncate)

```
Level 1 (no FKs):     patients, organizations, payers
Level 2:              providers → organizations
Level 3:              encounters → patients, organizations, providers, payers
Level 4:              claims → patients, providers, payers, encounters, organizations
Level 5:              claims_transactions → claims, patients, organizations, providers
Level 5 (clinical):   conditions, medications, observations, procedures,
                       allergies, immunizations, careplans, devices,
                       supplies, imaging_studies → patients + encounters
Level 5 (payer):      payer_transitions → patients + payers
```
