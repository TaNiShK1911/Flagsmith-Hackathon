# Verification Log

Record what you discover during the first-hour verification checklist.

## Flagsmith CLI

- [ ] `flagsmith --version` → version:
- [ ] `flagsmith init` → result:
- [ ] `flagsmith flag list --json` → works?
- [ ] `flagsmith flag update <flag> --value <v> --segment <id>` → works?
- [ ] `flagsmith flag delete <flag> --segment <id>` → works?
- [ ] `--type` flag for integers → needed? syntax:
- [ ] Remote evaluation delay → observed:

## Segment Matching

- [ ] Segment `free_tier` with trait `plan=free` → matches?
- [ ] Override visible to SDK on next request?

## Notes
