# Library coverage map

This map records the current coverage for shared behaviors and the rationale for retiring platform-bound surfaces. It is not a release checklist or a list of implementation batches.

| Retained behavior | Current tests | Coverage note |
| --- | --- | --- |
| Capture prepare, explicit request-id selection, idempotent commit, conflict, cancel, recovery, and local sync | `test_capture.py`, `test_capture_cli.py` | Temporary local vaults; gateway context fails closed before input or state access. |
| Four read tools, client permissions, gateway headers, approval scoping, stream upload, and old endpoint closure | `test_library_service.py`, `test_v2_auth.py`, `test_v2_mcp.py`, `test_v3_deployment.py` | Synthetic clients and request transports only. |
| Worker task protocol, retries, verified file bytes, media manifests, isolated reader, and resource guards | `test_worker_node.py`, `test_v2_worker.py`, `test_library_actions.py` | The node and publisher use the shared worker package. |
| Query parity, custom topic directories, Drive metadata, pagination, redaction, and ambiguous file rejection | `test_library_queries.py`, `test_v2_archive.py`, `test_v2_storage.py`, `test_library_service.py`, `test_library_characterization.py` | Local sample data and rclone-local storage only. |
| Video identity, caption parsing, note import, unique source IDs, CRLF normalization, and media fingerprints | `test_youtube_sources.py`, `test_worker_node.py`, `test_library_actions.py` | Public literature modules and worker delivery are the tested interfaces. |
| Topic creation, archive snapshots, idempotent publication, interrupted batches, same-name conflict, and rollback | `test_archive_creation.py`, `test_library_actions.py`, `test_v3_migration.py` | Receipt and migration fixtures use synthetic records with the documented V1/V2 layouts. |
| Provisioning, TLS export, client lifecycle, drive-grant separation, deployment boundaries, migration, and rollback | `test_v3_deployment.py`, `test_v3_migration.py`, `test_worker_service.py`, `test_library_windows.py` | Cross-platform JSON/CLI contracts and POSIX-only permission checks are separated. |

## Retired surfaces

Profile-bound installers, private-chat business transport, direct phone JSON endpoints, standalone visual-analysis calls, and the separate caption-only pathway are retired. Their reusable security and data behaviors are covered by shared client authorization, local capture, worker pipeline, archive, and service tests above. Old V1 directory names and receipt shapes appear only in temporary migration fixtures; no retired package is imported for them.
