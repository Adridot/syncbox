# Design

## Context

The recovery journal binds track identities and import references. It excludes artwork. Playlist pagination is shared with interactive sync and event imports.

## Goals / Non-Goals

Limit changes to background cover reads and disconnect. Keep foreground timing, title resolution, local audio, backups and the database schema unchanged.

## Decisions

- Clear artwork in the transaction after token removal and before recovery. Editing only cover fields in saved manifests preserves any committed import references that deleting whole previews would break.
- Pace reads at the cover client's request boundary. This reuses the existing page validation and keeps delays and network calls outside the app lock. Check the session before requests and before storing results.
- Use [Get Several Tracks](https://developer.spotify.com/personal/documentation/web-api/reference/get-several-tracks) for remaining IDs. Preserve the order of the requested IDs and Spotify's null slots. Keep each completed batch independently and respect the client's [shared cooldown](https://developer.spotify.com/personal/documentation/web-api/concepts/rate-limits-personal).

## Risks / Trade-offs

- A rejected batch can hide otherwise available covers. Keep the existing paced track lookup available for bad requests or a missing batch endpoint.
- An in-flight request can finish after disconnect. Reject obsolete responses under the lock before updating any rows.
