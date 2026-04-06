# ERD — takeda_dsa_db

## Schema Overview

| Schema | Table | Type | Rows |
|--------|-------|------|------|
| `raw` | `rep_activity` | Flat file / Source | 10,000 |
| `warehouse` | `cw_act_fact_pc_mnth` | Fact | 10,000 |
| `warehouse` | `t_cust_profile` | Dimension (HCP) | ~10,000 |
| `warehouse` | `cw_calendar_date` | Dimension (Date) | 730 |
| `warehouse` | `ref_sales_org` | Dimension (Territory) | 8 |
| `warehouse` | `vw_t_product_hierarchy` | Dimension (Product) | 5 |

---

## JOIN Keys

| raw.rep_activity | warehouse.cw_act_fact_pc_mnth |
|------------------|-------------------------------|
| `takeda_customer_id` | `tak_cust_id` |
| `takeda_territory_id` | `terr_code` |

---

## ERD Diagram

```mermaid
erDiagram

    raw_rep_activity {
        TEXT takeda_customer_id "HCP identifier (JOIN key)"
        TEXT cust_npi_id "National Provider ID"
        TEXT cust_full_name
        TEXT cust_title
        INT  hcp_decile
        TEXT hcp_segment
        TEXT cust_specialty_code
        TEXT cust_specialty_desc
        TEXT cust_address
        TEXT cust_city
        TEXT cust_state
        TEXT takeda_territory_id "Territory (JOIN key)"
        TEXT takeda_territory_name
        TEXT takeda_district_id
        TEXT takeda_district_name
        TEXT takeda_region_id
        TEXT takeda_region_name
        TEXT rep_id
        TEXT rep_name
        TEXT brand_name
        TEXT interaction_type
        TEXT period_type
        TEXT target_flag
        INT  no_of_calls
        TEXT roa
        TEXT indication
        DATE period_start_date
        DATE period_end_date
        DATE refresh_date
        TIMESTAMPTZ created_at
    }

    cw_act_fact_pc_mnth {
        TEXT call_id PK "Primary key"
        TEXT calendar_date_key FK "refs cw_calendar_date"
        TEXT product_key FK "refs vw_t_product_hierarchy"
        TEXT interaction_type
        TEXT terr_code FK "= takeda_territory_id (JOIN key)"
        TEXT tak_cust_id FK "= takeda_customer_id (JOIN key)"
        TEXT sales_org_key FK "refs ref_sales_org"
        TEXT act_group_id
        INT  no_of_calls
        TIMESTAMPTZ created_at
    }

    t_cust_profile {
        TEXT tak_cust_id PK "= takeda_customer_id"
        TEXT npi
        TEXT cust_full_name
        TEXT cust_specialty_code
        TEXT cust_specialty_desc
        TEXT cust_state
        TEXT cust_city
        TIMESTAMPTZ created_at
    }

    cw_calendar_date {
        TEXT calendar_date_key PK "YYYYMMDD"
        DATE month_begin
        DATE week_end
        DATE full_date
    }

    ref_sales_org {
        TEXT sales_org_key PK
        TEXT territory_code "= takeda_territory_id"
        TEXT territory_desc
        TEXT district_desc
        TEXT region_desc
        DATE align_period
    }

    vw_t_product_hierarchy {
        TEXT product_key PK "MD5 or -1"
        TEXT product_name
        TEXT brand_name
        TEXT market_name
        TEXT roa
    }

    raw_rep_activity ||--o{ cw_act_fact_pc_mnth : "takeda_customer_id = tak_cust_id"
    raw_rep_activity ||--o{ cw_act_fact_pc_mnth : "takeda_territory_id = terr_code"
    cw_calendar_date ||--o{ cw_act_fact_pc_mnth : "calendar_date_key"
    vw_t_product_hierarchy ||--o{ cw_act_fact_pc_mnth : "product_key"
    ref_sales_org ||--o{ cw_act_fact_pc_mnth : "sales_org_key"
    t_cust_profile ||--o{ cw_act_fact_pc_mnth : "tak_cust_id"
```

---

## Table Descriptions

### `raw.rep_activity`
**Type:** Flat file source data  
**Rows:** 10,000  
**Description:** Master rep activity table loaded from the flat file. Contains all HCP, territory, call, and period-level data. Primary source for Text-to-SQL queries.

| Column | Type | Notes |
|--------|------|-------|
| `takeda_customer_id` | TEXT | HCP identifier — **JOIN key** to fact table |
| `cust_npi_id` | TEXT | National Provider Identifier |
| `cust_full_name` | TEXT | HCP full name |
| `cust_title` | TEXT | e.g. Medical Doctor, Registered Nurse |
| `hcp_decile` | INT | 1–10 decile ranking |
| `hcp_segment` | TEXT | e.g. HIGH UC, HIGH CD |
| `indication_lean` | TEXT | UC / CD / BALANCED |
| `roa_preference` | TEXT | Route of administration preference |
| `cust_specialty_code` | TEXT | e.g. GAST, INTM, RGNR |
| `cust_specialty_desc` | TEXT | e.g. GASTROENTEROLOGY |
| `cust_address` | TEXT | Street address |
| `cust_city` | TEXT | City |
| `cust_state` | TEXT | State code |
| `cust_zip_code` | TEXT | ZIP code |
| `takeda_territory_id` | TEXT | Territory code — **JOIN key** to fact table |
| `takeda_territory_name` | TEXT | e.g. NEW ORLEANS, LA |
| `takeda_district_id` | TEXT | e.g. DS414 |
| `takeda_district_name` | TEXT | e.g. SOUTH CENTRAL |
| `takeda_region_id` | TEXT | e.g. RS103 |
| `takeda_region_name` | TEXT | e.g. WEST |
| `rep_id` | TEXT | Rep identifier |
| `rep_name` | TEXT | Rep full name |
| `brand_name` | TEXT | e.g. ENTYVIO |
| `market_name` | TEXT | e.g. INFLAMMATORY BOWEL DISEASE |
| `interaction_type` | TEXT | 17 possible values (F2F_CALL, PRESCRIBER CALL, etc.) |
| `target_flag` | TEXT | Y / N |
| `period_type` | TEXT | CR6M / M1 / M2 |
| `no_of_calls` | INT | Actual calls made |
| `total_planned_calls` | INT | Planned call target |
| `call_attainment` | NUMERIC(5,2) | Attainment ratio |
| `reach` | INT | Reach count |
| `frequency` | NUMERIC(5,2) | Call frequency |
| `roa` | TEXT | Route of administration |
| `indication` | TEXT | UC/CD / UC / CD / IBD |
| `email_sent` | INT | Emails sent |
| `samples_distributed` | INT | Samples given |
| `last_called_date` | DATE | Date of last interaction |
| `no_of_days_from_last_interaction` | INT | Days since last call |
| `period_start_date` | DATE | Period start |
| `period_end_date` | DATE | Period end |
| `refresh_date` | DATE | Data refresh date |
| `created_at` | TIMESTAMPTZ | Row insert timestamp |

---

### `warehouse.cw_act_fact_pc_mnth`
**Type:** Fact table  
**Rows:** 10,000  
**Description:** Core calls fact table. Each row is a sales call event. Joins to `raw.rep_activity` via `tak_cust_id` + `terr_code`.

| Column | Type | Key | Notes |
|--------|------|-----|-------|
| `call_id` | TEXT | PK | Unique call identifier |
| `calendar_date_key` | TEXT | FK | YYYYMMDD → `cw_calendar_date` |
| `product_key` | TEXT | FK | MD5 hash → `vw_t_product_hierarchy` |
| `interaction_type` | TEXT | | 17 possible values |
| `terr_code` | TEXT | FK | = `takeda_territory_id` — **JOIN key** |
| `tak_cust_id` | TEXT | FK | = `takeda_customer_id` — **JOIN key** |
| `sales_org_key` | TEXT | FK | → `ref_sales_org` |
| `act_group_id` | TEXT | | Activity group |
| `no_of_calls` | INT | | Number of calls |
| `created_at` | TIMESTAMPTZ | | Row insert timestamp |

---

### `warehouse.t_cust_profile`
**Type:** HCP Dimension  
**Rows:** ~10,000 (derived from `raw.rep_activity`)  
**Description:** Deduplicated HCP master derived from rep activity. One row per unique `tak_cust_id`.

| Column | Type | Key | Notes |
|--------|------|-----|-------|
| `tak_cust_id` | TEXT | PK | = `takeda_customer_id` |
| `npi` | TEXT | | National Provider Identifier |
| `cust_full_name` | TEXT | | HCP full name |
| `cust_specialty_code` | TEXT | | Specialty code |
| `cust_specialty_desc` | TEXT | | Specialty description |
| `cust_state` | TEXT | | State |
| `cust_city` | TEXT | | City |
| `created_at` | TIMESTAMPTZ | | Row insert timestamp |

---

### `warehouse.cw_calendar_date`
**Type:** Date Dimension  
**Rows:** 730 (2 years: 2024-01-01 to 2025-12-31)  
**Description:** Date spine. One row per calendar day.

| Column | Type | Key | Notes |
|--------|------|-----|-------|
| `calendar_date_key` | TEXT | PK | YYYYMMDD format |
| `month_begin` | DATE | | First day of the month |
| `week_end` | DATE | | Saturday of the week |
| `full_date` | DATE | | Full calendar date |

---

### `warehouse.ref_sales_org`
**Type:** Territory Dimension  
**Rows:** 8  
**Description:** Sales territory hierarchy — territory → district → region.

| Column | Type | Key | Notes |
|--------|------|-----|-------|
| `sales_org_key` | TEXT | PK | e.g. SO_T001 |
| `territory_code` | TEXT | | = `takeda_territory_id` |
| `territory_desc` | TEXT | | e.g. NEW ORLEANS, LA |
| `district_desc` | TEXT | | e.g. SOUTH CENTRAL |
| `region_desc` | TEXT | | e.g. WEST |
| `align_period` | DATE | | Alignment period date |

---

### `warehouse.vw_t_product_hierarchy`
**Type:** Product Dimension  
**Rows:** 5  
**Description:** Product master with brand and market hierarchy.

| Column | Type | Key | Notes |
|--------|------|-----|-------|
| `product_key` | TEXT | PK | MD5 hash or `-1` for unknown |
| `product_name` | TEXT | | e.g. Engage Meeting HCP w/ meal |
| `brand_name` | TEXT | | e.g. ENTYVIO |
| `market_name` | TEXT | | e.g. IBD |
| `roa` | TEXT | | Route of administration |

---

## Relationships

| Parent Table | Child Table | Join Condition | Cardinality |
|---|---|---|---|
| `raw.rep_activity` | `warehouse.cw_act_fact_pc_mnth` | `takeda_customer_id = tak_cust_id` | one-to-many |
| `raw.rep_activity` | `warehouse.cw_act_fact_pc_mnth` | `takeda_territory_id = terr_code` | one-to-many |
| `warehouse.cw_calendar_date` | `warehouse.cw_act_fact_pc_mnth` | `calendar_date_key` | one-to-many |
| `warehouse.vw_t_product_hierarchy` | `warehouse.cw_act_fact_pc_mnth` | `product_key` | one-to-many |
| `warehouse.ref_sales_org` | `warehouse.cw_act_fact_pc_mnth` | `sales_org_key` | one-to-many |
| `warehouse.t_cust_profile` | `warehouse.cw_act_fact_pc_mnth` | `tak_cust_id` | one-to-many |

---

## Indexes

| Table | Index Name | Columns |
|-------|-----------|---------|
| `raw.rep_activity` | `idx_rep_cust_id` | `takeda_customer_id` |
| `raw.rep_activity` | `idx_rep_terr_id` | `takeda_territory_id` |
| `raw.rep_activity` | `idx_rep_cust_terr` | `takeda_customer_id, takeda_territory_id` |
| `warehouse.cw_act_fact_pc_mnth` | `idx_fact_cust_id` | `tak_cust_id` |
| `warehouse.cw_act_fact_pc_mnth` | `idx_fact_terr` | `terr_code` |
| `warehouse.cw_act_fact_pc_mnth` | `idx_fact_cust_terr` | `tak_cust_id, terr_code` |
| `warehouse.cw_act_fact_pc_mnth` | `idx_fact_date` | `calendar_date_key` |
| `warehouse.cw_act_fact_pc_mnth` | `idx_fact_interaction` | `interaction_type` |