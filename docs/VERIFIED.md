# Verification Log

Verified at (UTC): 2026-11-28T14:15:21Z

## PASS: Version check
```
$ flagsmith --version
flagsmith version v2.0.0
```

## PASS: Flag list (--json)
```
$ flagsmith flag list --json --environment staging --no-input --project 56958
[
  {
    "feature": "llm_model_tier",
    "type": "standard",
    "description": "",
    "enabled": true,
    "value": "frontier",
    "segment_overrides": 0,
    "identity_overrides": 0,
    "code_references": 0,
    "lifecycle_stage": "new"
  },
  {
    "feature": "max_agent_steps",
    "type": "standard",
    "description": "",
    "enabled": true,
    "value": 10,
    "segment_overrides": 0,
    "identity_overrides": 0,
    "code_references": 0,
    "lifecycle_stage": "new"
  },
  {
    "feature": "rag_context_chunks",
    "type": "standard",
    "description": "",
    "enabled": true,
    "value": 8,
    "segment_overrides": 0,
    "identity_overrides": 0,
    "code_references": 0,
    "lifecycle_stage": "new"
  }
]
```

## PASS: Create string scratch flag (tt_probe)
```
$ flagsmith feature create tt_probe --value frontier --enabled --environment staging --no-input --project 56958
✓ Created feature tt_probe (308193)
Feature         tt_probe (308193)
Description     
Type            standard
Default value   frontier
Enabled         true
```

## PASS: Create integer scratch flag (tt_probe_int)
```
$ flagsmith feature create tt_probe_int --value 10 --enabled --environment staging --no-input --project 56958
✓ Created feature tt_probe_int (308194)
Feature         tt_probe_int (308194)
Description     
Type            standard
Default value   10
Enabled         true
```

## PASS: Update string flag segment override
```
$ flagsmith flag update tt_probe --value mini --segment 1207986 --yes --environment staging --no-input --project 56958
✓ Set tt_probe to "mini" for segment 1207986 in environment staging (KzKLgQ4RuUAQHVjkw83DdQ)
Feature    tt_probe
Type       standard
Segment    1207986
Priority   0
State      on
Value      mini
```

## PASS: Update integer flag segment override (--type integer)
```
$ flagsmith flag update tt_probe_int --value 3 --type integer --segment 1207986 --yes --environment staging --no-input --project 56958
✓ Set tt_probe_int to 3 for segment 1207986 in environment staging (KzKLgQ4RuUAQHVjkw83DdQ)
Feature    tt_probe_int
Type       standard
Segment    1207986
Priority   0
State      on
Value      3
```

## PASS: Read string segment override back
```
$ flagsmith flag get tt_probe --segment 1207986 --json --environment staging --no-input --project 56958
{
  "feature": "tt_probe",
  "type": "standard",
  "segment": {
    "id": 1207986,
    "name": "free_tier"
  },
  "priority": 0,
  "enabled": true,
  "value": "mini"
}
```

## PASS: Read integer segment override back
```
$ flagsmith flag get tt_probe_int --segment 1207986 --json --environment staging --no-input --project 56958
{
  "feature": "tt_probe_int",
  "type": "standard",
  "segment": {
    "id": 1207986,
    "name": "free_tier"
  },
  "priority": 0,
  "enabled": true,
  "value": 3
}
```

## PASS: Delete string segment override
```
$ flagsmith flag delete tt_probe --segment 1207986 --yes --environment staging --no-input --project 56958
✓ Deleted tt_probe override for segment free_tier (1207986) in environment staging (KzKLgQ4RuUAQHVjkw83DdQ)
```

## PASS: Delete integer segment override
```
$ flagsmith flag delete tt_probe_int --segment 1207986 --yes --environment staging --no-input --project 56958
✓ Deleted tt_probe_int override for segment free_tier (1207986) in environment staging (KzKLgQ4RuUAQHVjkw83DdQ)
```

## PASS: Cleanup scratch flags
```
$ bash -c flagsmith feature delete 'tt_probe' --environment staging --no-input --project 56958 --yes && flagsmith feature delete 'tt_probe_int' --environment staging --no-input --project 56958 --yes
✓ Deleted feature tt_probe (308193)
✓ Deleted feature tt_probe_int (308194)
```

