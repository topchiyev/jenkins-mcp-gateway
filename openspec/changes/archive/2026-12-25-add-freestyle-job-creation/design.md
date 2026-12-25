# Design

## Context

The gateway merges local tools with the plugin catalog. Existing mutations assume a source job, and replacement requires a verified download. Neither exists during creation.

## Goals / Non-Goals

Reuse approval, upload bounds and session isolation without weakening replacement checks. Do not copy items, provision folders, trigger builds, change Pipeline behavior or introduce a plugin-specific configuration schema.

## Decisions

- Register one local mutation. A sole `job` prepares a minimal fixed `<project/>` definition. For custom XML start with `job, size, sha256`, append `transfer, offset, dataBase64` chunks (8 KiB decoded maximum), then prepare with `transfer` alone. Reject mixed shapes. Chunking avoids inline message limits.
- Reuse encrypted ConfigTransfer state with a distinct creation kind, no source revision dependency, and sealed bytes for both modes. Share chunk validation but never accept creation transfers for replacement or vice versa. Apply existing XML checks and require the literal unqualified project root without type overrides or alternate encodings. Preserve original bytes rather than reserializing plugin fields.
- Bind JobAction to transfer, path, mode, size and digest. Show these and a value-free section summary with a warning about executable steps and triggers. Resume with `action` alone through the existing atomic claim. Recheck grant, transfer, bytes and destination before posting.
- Validate path segments, check folder class and visible conflicts at preparation and execution. POST XML to the parent's native createItem endpoint with the leaf as the name query parameter. Jenkins enforces Job/Create and final uniqueness, including hidden items. Never fall back to config replacement.

## Risks / Trade-offs

- A preflight cannot prevent races → rely on create-only semantics; handle ambiguous responses as uncertain, never replay.
- Custom XML can activate triggers → warn reviewers and protect content; Jenkins remains responsible for plugin validation and permissions.

## Migration Plan

Reuse current state tables. After separately authorized deployment refresh client discovery. Rolling back gateway code removes the tool, not jobs already created.
