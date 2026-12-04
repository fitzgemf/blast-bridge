# External training records CSV

Schema `blastbridge.external-training-records` version 1 accepts UTF-8 CSV, with or without a
byte-order mark. Use a file of at most 1 MB (1,000,000 bytes) and 500 data rows. The header must
match exactly, including column order.

```csv
source_system,external_record_id,event_date,weapon,event_type,training_context,location,crew_name,physical_event_count,participant,position
```

Use one row per participant. Repeat the source system and external record ID for every participant
in the record. BlastBridge strips surrounding whitespace and matches those identifiers
case-insensitively. The source system cannot contain a colon. The same external key can be stored
only once, including after the first record is rejected or superseded.

- Use an event date in `YYYY-MM-DD` format on or before the import date.
- Use a unique exact weapon catalog ID, canonical name, or alias. Use a unique exact roster ID,
  display name, or callsign for each participant. A participant can appear once per record.
- Use an event type and context enum value or its readable label, for example `weapon firing`,
  `annual training`, `CTC/large-scale exercise`, or `home station`. Positions accept the value
  or display label, such as `chief` or `Launcher chief`. These fields are case-insensitive.
- Repeat the event date, weapon, type, context, and location consistently across the record. Leave
  the location blank when it was not recorded.
- Give each crew a name and repeat its physical launch count consistently across its rows. Use an
  integer from 1 to 999 when documented. A blank count or `Unknown` preserves an unknown count.

The preview reports unresolved inputs and highlights possible related records. Committing a ready
record creates a draft with the source identifiers, filename, SHA-256 file hash, and CSV line
numbers. Human review is required before a draft affects personnel history. Re-importing the same
external key leaves its stored record untouched.

The [fictional sample](demo/sample-external-training-records.csv) includes a previously unknown
count, conflicting count evidence, a new event with an unknown count, and a participant name that
cannot be resolved. Use an import date on or after November 12, 2026 to preview all examples.
