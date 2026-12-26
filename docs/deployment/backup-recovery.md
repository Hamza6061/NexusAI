# Private pilot backup and recovery verification

This host-side utility creates a consistent backup of the single running
private Compose application's named data volume. It gives operators a
repeatable restore drill without modifying a live database or starting a
second application against production data.

## Before starting

- Schedule a short maintenance window. The app is stopped during capture;
  the reverse proxy remains running and requests may fail temporarily.
- Start the documented private Compose deployment and wait for a healthy app.
  Do not run other maintenance commands or start other writers concurrently.
  The application and offline operator CLI cooperate using the existing
  exclusive maintenance lock; it is advisory, not protection against arbitrary
  out-of-band processes.
- Choose an **encrypted, owner-only local destination outside the repository**.
  ZIP archives are **not encrypted**, and contain the private volume contents,
  including documents, accounts, conversations, research and usage information.
  File permissions alone do not encrypt data. Use an encrypted filesystem
  (for example, an appropriately configured encrypted Mac volume), restrict
  access to the machine and never upload the archive to Git or an AI service.
- Allow sufficient free disk space for the archive and an uncompressed restored
  copy. The utility accepts at most 20,000 regular files and 10 GiB of
  uncompressed payload. It requires a local compatible Docker context, Python
  3.12+, a POSIX filesystem with file locks and hard links, and the existing
  private image, without pulling or building another image.

## Create a verified backup

From the repository root on the deployment host, using your local Python:

```bash
# Substitute your chosen encrypted backup location.
python deploy/recovery.py backup --directory /path/to/encrypted/private-backups
```

A new directory is created with mode 0700; existing directories must already
be owned by the operator with no group or other permissions. The script:

1. Inspects the single healthy app container to identify its exact image and
   managed data volume.
2. Stops the app and starts a temporary helper using that image, non-root,
   network disabled, read-only root and read-only source volume. It takes the
   exclusive maintenance lock and streams the regular files into a private
   temporary ZIP, without passing the deployment environment or secrets mount.
3. Attempts to restart the app even when capture fails, waiting for health.
4. Reconstructs files into a separate private temporary directory, verifies
   the manifest, SHA-256 and byte counts, then opens all recognised SQLite
   databases for integrity and foreign-key checks. The account database must
   contain the expected account and session tables.
5. Removes the temporary reconstruction and publishes a mode 0600 archive
   only after capture, restart and verification succeed. An existing backup
   is never overwritten. The output includes the archive path, verified counts
   and archive SHA-256. Retain the hash separately in a trusted location.

This procedure needs no external model calls, web search or downloading.
Regular file contents are copied together, including indexes and any SQLite
sidecars present after shutdown. The lock file, empty directories, original
ownership and file metadata are not included. Symlinks, hard-linked files and
special files are refused.

## Verify an existing backup again

```bash
python deploy/recovery.py verify /path/to/encrypted/private-backups/ARCHIVE.nexusai-backup.zip
```

Replace the placeholder with the actual archive path printed by the backup
command. The archive must be a private regular file in an owner-only directory
outside the repository. The restored copy is removed on ordinary success or
failure. Verification rejects unexpected, duplicate or unsafe archive paths,
file-size mismatches, unsupported manifests, corrupt bytes and invalid databases.
Keep trusted backups only: internal hashes detect corruption but do not
authenticate the archive or prove its origin.

## Failure handling and scope

If the command reports failure, inspect app health locally. If necessary:

```bash
docker compose --env-file .env.deploy up -d --no-deps --no-build --no-recreate --wait --wait-timeout 180 app
docker compose --env-file .env.deploy ps
```

No backup is published if capture, restart or isolated verification fails.
Do not remove the live volume or run `down -v`. A hard kill or system crash can
leave private temporary files named `.nexusai-capture-*` or
`.restore-drill-*` in the destination; inspect and remove them securely after
confirming no backup is in progress, and confirm service recovered.

This is a **file reconstruction and SQLite verification drill, not a live
application restore or a full disaster-recovery certification**. It does not
boot the restored workspace, rebuild indexes, check index/document consistency,
or test live model quality. The archive covers only the application's data
volume, not the separate TLS volumes, deployment configuration, embedding
model cache built into the image or external provider credentials. Maintain
secure separate recovery copies of required deployment settings, secrets,
TLS material and reproducible image/model assets. If secrets were manually
stored inside the data volume, they are part of the archive.

Before an actual disaster restore, use a separately isolated deployment and
new empty volume with the appropriate application/schema version. Revoke all
restored sessions before serving users and reconcile account changes, audit
records and quota/billing state since the backup; restoring old data can
resurrect revoked sessions or outdated state. Validate real document retrieval,
tenant isolation and authenticated health before cutover. Do not overwrite
the existing live volume. Full service recovery and cutover remain an
operator-controlled procedure; this utility intentionally has no live restore
command.
