# Sprint 37 — Cross-platform client API foundations

**Status:** In progress. Issue #424.

## Story 37.1 — Public post collection

Implemented; PR #426 merged with passing CI. GET `/api/v1/posts` returns public posts in descending ID order, with `limit` (1–100, default 25) and optional positive `before` cursor. `pagination.next_before` is null on the final page. Exclude removed, future scheduled and all Space-linked posts. Reuse public serializer and rate limits. Reject malformed pagination with 400. This is not a personalized feed.

## Story 37.2 — Authentication and API gaps

Assess scoped credentials, secure client sign-in and revocation, feed, profiles, Spaces and notification gaps. Do not embed secrets or weaken authorization.

Client logout: `DELETE /api/v1/account/credential` revokes only the presented active bearer credential, regardless of its supported scope, returns 204 with no-store, and retains existing rate limits. Browser sessions alone cannot authorize revocation. Other device credentials remain active. Implementation and regression tests in review.

Remaining gaps: interactive client sign-in and token issuance (currently operator-issued credentials), personalized feed, profile and member-authorized Space reads, notifications, and secure OS-specific token storage. Do not ship a password-based token shortcut or embed shared credentials.

## Story 37.3 — Architecture and prototype scope

Compare shared-code client options across Windows, macOS, Linux, Android, iOS/iPadOS and web; select a staged MVP with accessibility and distribution constraints. No paid services authorized.

Target buyer: SMB community operator seeking easier member access. Hypothesis: installable clients reduce access friction and improve participation; validate with pilot users. Existing responsive web experience is the baseline alternative.
