## Purpose

Limit provider waits and ensure the result of a network request still belongs to the intended account and target.

## ADDED Requirements

### Requirement: Provider requests terminate predictably

The system SHALL share one connection deadline across address families, distinguish transport failures from local errors and stop automatic retries when Spotify reports exhausted quota.

#### Scenario: IPv6 cannot connect

- **WHEN** the first address family is unavailable and another family works
- **THEN** the request can connect through the next family within budget

### Requirement: Results remain bound to the request

Each synchronization SHALL publish a consistent outcome per source and SHALL discard responses that have lost their original source, account or revision. Changes to source rows, metadata and history SHALL commit together.

#### Scenario: Another playlist reuses a removed source identifier

- **WHEN** the old request returns after the source was replaced
- **THEN** it cannot populate the new playlist

#### Scenario: Partial provider failure

- **WHEN** one source fails after an earlier source succeeded
- **THEN** the response accounts for every source without counting failures as successes
