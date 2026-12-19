# Sprint 37 — Cross-platform client API foundations

**Status:** In progress. Issue #424.

## Story 37.1 — Public post collection

Implemented; PR #426 merged with passing CI. GET `/api/v1/posts` returns public posts in descending ID order, with `limit` (1–100, default 25) and optional positive `before` cursor. `pagination.next_before` is null on the final page. Exclude removed, future scheduled and all Space-linked posts. Reuse public serializer and rate limits. Reject malformed pagination with 400. This is not a personalized feed.

## Story 37.2 — Authentication and API gaps

Assess scoped credentials, secure client sign-in and revocation, feed, profiles, Spaces and notification gaps. Do not embed secrets or weaken authorization.

Client logout: `DELETE /api/v1/account/credential` revokes only the presented active bearer credential, regardless of its supported scope, returns 204 with no-store, and retains existing rate limits. Browser sessions alone cannot authorize revocation. Other device credentials remain active. Merged in PR #434.

Remaining gaps: interactive client sign-in and token issuance (currently operator-issued credentials), profile and member-authorized Space reads, notifications, and secure OS-specific token storage. Do not ship a password-based token shortcut or embed shared credentials.

Following feed: `GET /api/v1/feed/following` requires `posts:read`, returns the caller's and followed accounts' public posts with the existing bounded cursor contract, excludes Space-linked, removed and future posts, and uses no-store. This is a following-only feed, not the full web timeline (reposts, polls and ranking are not included). Merged in PR #436 with passing CI.

Own profile: `GET /api/v1/account/profile` requires `posts:read`, exposes only caller ID, username and nullable bio, and prevents caching. Regression tests cover scope, revocation and exact field allowlist. Merged in PR #438 with passing CI. Other-user profile browsing and editing remain future work.

Notification inbox: `GET /api/v1/account/notifications` provides scoped, account-isolated, paginated read-only access with no-store and redaction of nonpublic linked posts. CI pending. Mark-read, deletion and push delivery remain future work.

## Story 37.3 — Architecture and prototype scope

Compare shared-code client options across Windows, macOS, Linux, Android, iOS/iPadOS and web; select a staged MVP with accessibility and distribution constraints. No paid services authorized.

Target buyer: SMB community operator seeking easier member access. Hypothesis: installable clients reduce access friction and improve participation; validate with pilot users. Existing responsive web experience is the baseline alternative.

### Community workflow increment

Six additional endpoints: unread count, mark read/unread, delete notification, joined Spaces list, Space detail, member-only Space posts. Separate notification mutation scope; membership checked per request, hidden/removed/future posts excluded, private responses no-store. Regression tests added; CI pending. Next: interactive sign-in and installable client prototype. Group related workflows into larger sprint increments.
