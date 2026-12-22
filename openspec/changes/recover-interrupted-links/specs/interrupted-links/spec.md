## Purpose

Reconcile local references safely when a collection operation outlives the Syncbox process.

## ADDED Requirements

### Requirement: Reconcile interrupted local links

Syncbox SHALL persist the intended local changes before a duplicate, library or event collection commit. Recovery SHALL operate on the application database alone.

#### Scenario: The collection commit is durable

- **WHEN** a restart finds the exact expected collection result and the original local rows
- **THEN** the application links and journal removal commit together once

#### Scenario: The collection did not commit

- **WHEN** the current state exactly matches the pre-write state and differs from the intended result
- **THEN** the journal is cleared without changing the links

#### Scenario: The outcome cannot be proven

- **WHEN** either database diverges, the volume is unavailable or the collection is open
- **THEN** the journal survives, conflicting writes pause and diagnostics remain available
