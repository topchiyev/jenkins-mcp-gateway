# Manage Jenkins jobs through MCP

Refresh tool discovery after installing or upgrading the [gateway](../README.md). These tools are added to the Jenkins MCP Server plugin's catalog. If names collide, the plugin's tool takes precedence and its own rules apply.

| Tool | Start with |
| --- | --- |
| `createFreestyleJob` | `job` alone for an empty job, or `job`, `size`, and `sha256` for a complete Freestyle configuration |
| `enableJob`, `disableJob` | `job`, the full path of one job, such as `folder/sample` |
| `getJobConfig` | `job`, to start a full `config.xml` download |
| `setJobConfig` | `baseTransfer`, `size`, and `sha256`, to start a complete XML replacement |
| `renameJob` | `job` and a `newName` in the same parent |
| `moveJob` | `job` and an existing destination `folder`; `""` means Jenkins root |
| `deleteJob` | `job`; only individual jobs are eligible |

The gateway uses the connected user's Jenkins permissions, not a shared administrator identity. The gateway supports Freestyle and Pipeline jobs. Each operation also needs native support from Jenkins. Folders are not mutation targets. Rename and move do not update references to the old path. Delete can permanently remove build history and artifacts.

## Approve a change

Every gateway-owned mutation requires the requesting user to sign in to Jenkins in a browser and approve the exact request. Stateless calls receive an `approvalUrl`. An earlier initialize request cannot prove URL elicitation support for the current caller. Approval does not itself mutate the job. After approval, call the same tool with only `{ "action": "<returned action ID>" }`. An action cannot execute twice. If the result is `uncertain`, check the job before submitting a new action. Deletion additionally requires typing the full job path on the approval page.

## Create a Freestyle job

Use `createFreestyleJob` for every step below. The connected user needs Jenkins `Job/Create` permission at the root or in the existing destination folder. Use a new full path: creation never overwrites an item or creates missing folders. For Pipeline jobs, use the upstream `createPipeline` tool if the plugin offers it. Gateway approval does not apply to that tool.

- **Empty:** Send `{"job":"sample"}` to request approval for a root job without build steps or triggers.
- **Configured:** Start with `{"job":"team/sub/sample","size":12345,"sha256":"…"}`, substituting the exact byte count and lowercase SHA-256 of a complete UTF-8 `<project>` document (up to 2 MiB). No baseline download is needed. Send `{"transfer":"…","offset":0,"dataBase64":"…"}` with at most 8 KiB of original bytes per chunk. Follow each returned `nextOffset` until `complete` is true, then send `{"transfer":"…"}` to request approval. Review the XML in a trusted client: build steps can execute commands and triggers can start builds automatically.
- **Finish either mode:** After browser approval, send only `{"action":"…"}`. Jenkins receives one creation request, not a separate configuration update or build request. If the result is `uncertain`, check the destination in Jenkins before requesting another creation.

## Read a job configuration

`getJobConfig` requires verified `Job/Configure` access for the exact job. The permission check currently recognizes Jenkins **2.580.2** only. An unrecognized controller version or configuration form blocks full-config reads and replacements. An HTTP 200 from Extended Read is not proof of edit access. Decode each `dataBase64` chunk to bytes and follow `nextOffset` with `{ "transfer": "…", "offset": … }` until it is null. The maximum document size is 2 MiB; chunks are at most 8 KiB before encoding. Use an assistant and client you trust with sensitive XML. Base64 is not redaction, and clients can retain tool output in transcripts. Do not paste raw config into chat or logs.

## Replace a job configuration

Edit the downloaded UTF-8 XML as a complete document, preserving nested and plugin-specific fields. Start `setJobConfig` with the download handle as `baseTransfer` and the replacement's exact byte `size` and SHA-256 (`sha256`). Upload its bytes with `transfer`, `offset`, and `dataBase64`, then call with `transfer` alone to request review. The gateway checks the reviewed base again before sending the replacement. This is a stale-write check, not an atomic lock on edits made directly in Jenkins. A write normally returns an encrypted, short-lived `backupTransfer` for reading the pre-change XML; to restore it, start from a fresh baseline and submit the saved XML as a separately approved replacement. Transfers expire after at most 20 minutes and approvals after at most 10 minutes.

Tests verify the flow against simulated Jenkins, including a local upgrade with existing OAuth state. They do not perform live job mutations or replace an operator's review of a proposed edit.
