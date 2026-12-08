# FedRAMP Rules (FRR) to OSCAL

This parses the [JSON file published by FedRAMP](https://raw.githubusercontent.com/FedRAMP/rules/main/fedramp-consolidated-rules.json) containing the FedRAMP Consolidated Rules for 2026 (schema version 33). It creates an OSCAL Catalog with the FedRAMP Rules and Key Security Indicators, and OSCAL Profiles for 20x Class A, B, and C as well as Rev 5 Class B, C, and D. (Class A is not available under the Rev 5 path; 20x Class D is reserved for future use pending FedRAMP PMO data.) A Rev 5 Tailoring profile is also produced; the Rev 5 class profiles import it rather than the NIST catalog directly.

Each class profile is further split by audience — Provider, Assessor, Agency, FedRAMP, and Advisor — yielding a separate profile file per class-audience combination.

![Hierarchy Diagram](./docs/assets/CR26_Catalog_Profile_Hierarchy.png)

## Data Folder Layout

```
data/
├── raw/            Source JSON files (downloaded and cached here on first run)
│   ├── fedramp-consolidated-rules.json
│   └── NIST_SP-800-53_rev5_catalog.json
├── schemas/        JSON schemas for FedRAMP rule and document types
├── interim/        Intermediate outputs produced during a run
│   ├── index.txt
│   └── unhandled.json
├── OSCAL/          Generated OSCAL catalog and profile files
│   ├── {json,xml,yaml}/
│   │   ├── FedRAMP_2026_OSCAL_catalog.{json,xml,yaml}
│   │   ├── FedRAMP_2026_OSCAL_profile_Rev5-Tailoring.{json,xml,yaml}
│   │   ├── provider/   FedRAMP_2026_OSCAL_profile_{class}_provider.{fmt}
│   │   ├── assessor/   FedRAMP_2026_OSCAL_profile_{class}_assessor.{fmt}
│   │   ├── agency/     FedRAMP_2026_OSCAL_profile_{class}_agency.{fmt}
│   │   ├── fedramp/    FedRAMP_2026_OSCAL_profile_{class}_fedramp.{fmt}
│   │   └── advisor/    FedRAMP_2026_OSCAL_profile_{class}_advisor.{fmt}
│   where {class} is one of: 20X-A, 20X-B, 20X-C, Rev5-B, Rev5-C, Rev5-D
└── scenarios/      Example CPO and SDR scenario files
```
