## Purpose

Reconcile local references safely when a collection operation outlives the Syncbox process.

## ADDED Requirements

### Requirement: Reconcile interrupted local links

Syncbox SHALL persist the intended local changes before a duplicate, library, event or track removal collection commit. Recovery SHALL operate on the application database alone.

#### Scenario: The collection commit is durable

- **WHEN** a restart finds the exact expected collection result and the original local rows
- **THEN** the application links and journal removal commit together once

#### Scenario: The collection did not commit

- **WHEN** the current state exactly matches the pre-write state and differs from the intended result
- **THEN** the journal is cleared without changing the links

#### Scenario: The outcome cannot be proven

- **WHEN** either database diverges, the volume is unavailable or the collection is open
- **THEN** the journal survives, conflicting writes pause and diagnostics remain available
- **AND** the status names the operation and the reason

#### Scenario: The same drive comes back under another device number

- **WHEN** the volume was unplugged and plugged back in, and its files are otherwise identical
- **THEN** a new check can prove the outcome without restarting Syncbox

#### Scenario: The user settles what cannot be proven

- **WHEN** the operation is blocked and the user has answered for every listed track
- **THEN** the recognized tracks are linked, the others keep their state, and the journal is cleared in the same transaction
- **AND** a track absent from the collection or without its tag cannot be linked

#### Scenario: The playlist of the event is gone

- **WHEN** the user settles an event whose smart playlist was removed or changed since
- **THEN** none of its tracks can be linked, and sending them again restores the playlist without importing twice

#### Scenario: The music folder is lost or moved

- **WHEN** the operation is blocked and the configured music folder does not exist
- **THEN** the user can still review and settle it, with each file shown as missing, and then change the folder

#### Scenario: The write that was just cut

- **WHEN** a send or a merge fails after its journal was written
- **THEN** the refusal says that the collection may have received it, never that nothing was done

#### Scenario: Something changed while the user was looking

- **WHEN** the collection or the local rows differ from the reviewed list
- **THEN** the answers are refused with `stale_snapshot` and the journal survives

#### Scenario: The outcome is told

- **WHEN** a check settles the operation
- **THEN** the status keeps the outcome until the engine stops or a later send or merge succeeds, and nothing is sent again
