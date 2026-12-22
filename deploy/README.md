# Running Curata

[Build from source](../README.md#first-installation) · [Publish shelves](#network-and-publication) · [Switch configurations](#switching-aiometadata-configurations) · [Troubleshoot](#capacity-and-troubleshooting) · [Back up and restore](#upgrades-recovery-and-rollback)

## First start

Follow the [first installation](../README.md#first-installation) from the root of a clean source copy. Build on the same Linux host and CPU architecture that will run Curata. The Dockerfile pins the base image and verifies the hashes of the Python packages. The Compose service uses the local `curata:0.14.9-rc.1` image with pulling disabled. If that image is missing, rebuild the matching source.

Run all subsequent `docker compose` commands from your instance directory, `curata-stack`. Keep the directory and Compose project name stable so the same named volumes stay attached. Use a clean shell without inherited `CURATA_*` or Compose overrides. Keep your private `.env` and any local overrides here, outside the source checkout. [Shell variables override values from the file](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/).

Once `docker compose ps` shows a healthy service, check [readiness](http://127.0.0.1:8765/ready) on the host. Expect `ready` to be true and the release to match the tag. Only the local machine can reach the published dashboard port on a standard [Docker Engine 28+ loopback configuration](https://docs.docker.com/engine/network/port-publishing/). For a remote server, run this on your own computer with the correct SSH destination. Leave the tunnel open while using Curata.

```sh
ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 user@host
```

Use [http://127.0.0.1:8765](http://127.0.0.1:8765/) in your browser. To replace an expired code before you create the first account, run the following in a private terminal on the server. Each code replaces the previous one and expires in 15 minutes.

```sh
docker compose exec curata python -m dashboard.account setup-code --data-dir /data
```

After setup, save your draft. Restart with `docker compose restart curata` and confirm that you can sign back in and see the same draft before publishing.

## Discovery data

The source build uses your TMDB connection and local cache. It excludes Essential and Expanded. Leave `CURATA_LIBRARY_SOURCE` empty. The template starts without a library download host. All editions need metadata for automatic shelves. A small cache or narrow filters can produce short shelves or repeated headings.

If setup says **both libraries are included in this Docker image**, choose **Next** to install Essential, select Expanded for a larger catalog, or choose **Skip** to keep built-in discovery. The library files come from the image. No separate model download, API subscription or library server is needed. Curata verifies the files and keeps the selected library in the data volume across restarts. Keep the same volume when replacing the container. New images can carry updated library data.

Existing owners can select or change tiers under **Integrations → Discovery Library**. Wait for **Ready**, generate a new preview and check the next rotation. Installing a library does not publish anything. Scheduled rotations use the library only after you publish a reviewed homepage with that tier. To return to built-in discovery, choose **Remove library**. This releases the installed copy and leaves the image intact.

## Personalization and playback

Use the Curata interface for provider credentials. Under **Integrations → TMDB**, supply an API Read Access Token or v3 API key for title metadata and discovery. The Taste Profile quiz and trackers are optional. **Integrations → Tracker** offers four ways to sync.

| Tracker | What to enter |
| --- | --- |
| Trakt | Register your application with redirect URI `urn:ietf:wg:oauth:2.0:oob`. Enter the Client ID and a secret only if Trakt issued one. Approve the device code. |
| MDBList | Use the API key from Preferences → API. |
| PublicMetaDB | Use the API key from Settings → API. |
| SIMKL | Register an AUTH V2 application for TV, devices & command line. Curata uses a Client ID and PIN approval. The PIN flow needs no Curata callback URL. |

Only one tracker is active. Switching trackers can clear saved previews. Sync the new tracker, update title details in **Taste Profile** and generate a new preview. Use **Settings → Trailers** for autoplay, countdown, audio and language. These choices are local to the browser. See [data use and credits](NOTICES.md).

## Network and publication

Publishing is optional and starts disabled. The Curata dashboard listens on host loopback at port 8765. Its separate catalog listener at port 8766 serves feed requests and a health check to AIOMetadata. Keep both ports off public interfaces. The examples below assume both services run on the same Docker host in separate Compose projects.

### Connect the two services

Create a [shared Docker network](https://docs.docker.com/compose/how-tos/networking/#use-an-existing-external-network) for only these two services. Choose another name throughout if `curata-media` already exists.

```sh
docker network create curata-media
```

In `curata-stack/compose.override.yaml`, add the following. Keep the `curata` service name so AIOMetadata can reach the catalog URL `http://curata:8766`.

```yaml
services:
  curata:
    networks: [curata-media]
networks:
  curata-media:
    external: true
```

In the **AIOMetadata project**, add the same external network to its service. This example assumes the service is named `aiometadata` and already uses its project's default network. Substitute its actual service name and retain all existing networks, including any that connect it to its database. Merge changes into existing sections.

```yaml
services:
  aiometadata:
    networks: [default, curata-media]
networks:
  curata-media:
    external: true
```

In **each** project directory, check the merged file with `docker compose config --quiet` and apply it with `docker compose up -d --wait`. [Compose reads the override file automatically](https://docs.docker.com/compose/how-tos/multiple-compose-files/merge/). From the AIOMetadata project, check the catalog route. Expect a JSON response with status `ok`.

```sh
docker compose exec aiometadata node -e "fetch('http://curata:8766/health').then(r => r.json()).then(console.log)"
```

### Allow AIOMetadata to fetch shelves

The health command above tests the Docker network. AIOMetadata also [checks private destinations starting in 4.1](https://github.com/cedya77/aiometadata/releases/tag/v4.1.0). A working network and a saved configuration can still leave every shelf empty.

1. Open `/dashboard/settings` on your **AIOMetadata** server. Sign in as its administrator. Keep the admin key out of Curata.
2. Under **Server & Storage → Private Hosts Allowed for Addons**, add `curata` to the comma-separated list and save. Keep any existing entries. With a custom `CURATA_CATALOG_ORIGIN`, use its hostname only, without the protocol, port or path.
3. Keep this permission limited to the intended host. It applies to the entire AIOMetadata server and all reachable ports on that host. Avoid `*` and keep both Curata ports private.

Alternatively, set [`OUTBOUND_ALLOWED_PRIVATE_HOSTS`](https://github.com/cedya77/aiometadata/blob/dev/docs/ENVIRONMENT_VARIABLES.md#outbound_allowed_private_hosts) in the **AIOMetadata** service environment and recreate that service. For a new list, use `OUTBOUND_ALLOWED_PRIVATE_HOSTS=curata`. If a dashboard override exists, edit it there. With persistent settings, you only need to do this once per server and hostname.

### Validate the destination

Return to `curata-stack`. Use the HTTPS address reachable by the Curata container, such as `https://metadata.example.com`. Include a port if needed. Omit paths and query strings. Keep your address choice stable because Curata checks both the address and configuration UUID.

For a trusted, isolated Docker bridge, you can instead use an internal address such as `http://aiometadata:3232`. This sends credentials over the bridge in plain HTTP. Enable it **only** on an isolated, trusted network. Set `CURATA_AIOMETADATA_DOCKER_HTTP=1` in the local `.env`, run `docker compose up -d --wait` and use the service name and container port everywhere below. Do not use `localhost` for another container.

1. In **Integrations → AIOMetadata**, enter your server address, configuration UUID and configuration password. Choose **Validate connection**. Curata checks configuration access, stores the credentials encrypted and saves a private backup in the backup volume. It also asks AIOMetadata to fetch a temporary shelf with one synthetic title through its guarded manifest endpoint. The test sends no private feed link or history. Look for **Catalog access verified**. This tests the return path before the first publication. Verify the actual shelves in your client after publishing.
2. Independently confirm the intended server and configuration. Run this in a private terminal, substituting the **same address**. Enter the UUID and password only at the prompts.

   ```sh
   docker compose exec curata python -m dashboard.production_check snapshot --url https://metadata.example.com --out-dir /backup
   ```

3. Keep the backup protected. Compare the start of the printed fingerprint with the one in Curata. Stop if they differ. The full fingerprint is the SHA-256 digest of the lowercase, dashed UUID without a trailing newline.

### Approve publishing

The server administrator sets both values below in the private `.env`. Replace the example address and placeholder with the verified origin and **all 64 lowercase hexadecimal characters** of the printed fingerprint. The legacy `TEST` names enable **real writes**. Keep the UUID and password out of Compose. Use `chmod 600 .env` to restrict access.

```dotenv
CURATA_PUBLISH_TEST_URL=https://metadata.example.com
CURATA_PUBLISH_TEST_FINGERPRINT=replace_with_full_fingerprint
```

Run `docker compose up -d --wait` and reload Curata. For a first publication, open **Homepage Studio**, generate a preview and review **Proposed** before choosing **Publish**. Check names, order and content on the receiver. For a previously published homepage, follow [Switching configurations](#switching-aiometadata-configurations).

### Optional HTTPS dashboard

For a host-side reverse proxy, require authenticated access over HTTPS, preserve the incoming Host and Origin and forward to `127.0.0.1:8765`. Set `CURATA_DASHBOARD_ORIGIN` to the exact HTTPS origin without a path in the private `.env` and recreate with `docker compose up -d --wait`. Use that HTTPS URL for sign-in. Curata allows dashboard requests from loopback and the Docker gateway by default. A proxy running in another container needs separate configuration. Verify sign-in and sign-out before connecting providers.

## Switching AIOMetadata configurations

Curata identifies the destination by its server address and configuration UUID. Changing the login associated with the same configuration does not move your homepage. If you disconnected it, validate the same address and UUID in **Integrations → AIOMetadata** and choose **Sync published homepage** to resume rotations.

To move an existing homepage to a different configuration, leave your draft as it is. Curata copies the **published** shelves, including their order and stable IDs. The switch keeps the existing rotation schedule, so an overdue group may refresh soon after verification.

1. Resolve any pending publication. Back up Curata and both AIOMetadata configurations. In **Integrations → AIOMetadata**, disconnect the old configuration. Automatic updates pause and the old links keep serving the last publication.
2. Enter the new server address, configuration UUID and configuration password. Choose **Validate connection**. This reads the destination without publishing. If you get HTTP 403, check the address reachable from Curata, any proxy access rules and the credentials for that configuration. A browser login alone does not grant the Curata server access.
3. Follow [Validate the destination](#validate-the-destination) to obtain a fresh snapshot and fingerprint for the new configuration. Ask the server administrator to [approve the new destination](#approve-publishing). Keep `CURATA_CATALOG_ORIGIN` unchanged.
4. Reopen **Integrations → AIOMetadata**. Choose **Switch configuration**, review the destination and confirm. Once Curata verifies the write, it activates fresh feed links and resumes rotations. Check the shelves in the new configuration. Curata leaves the old configuration untouched, so its old rows can remain visible with inactive links. Any previously cached titles may still appear.

If the outcome is uncertain, leave the new connection and its approval in place. Choose **Check publication** to read back that destination. Do not resend the switch. If Curata reports conflicting catalogs, compare them with the receiving configuration's backup before making any changes. Curata will not take over unrecognized rows.

The new links serve the transferred shelves and subsequent publications. Rolling back the homepage in Studio deliberately publishes the selected older shelves to the **current** destination. It does not switch accounts. Keep older backups and application versions isolated during recovery. Restoring a pre-switch backup can bring back retired links, and older software may expose earlier publications to the new destination.

## Revoking a compromised catalog link

Anyone with the private feed address and network access can read the catalogs it serves. Disconnecting AIOMetadata pauses synchronization and keeps published feeds working. Signing out revokes account sessions only. To invalidate the private feed for **every shelf** of this owner, use the stopped-service command below. It changes local state only.

1. Immediately close access to the feed port and any proxy route serving catalogs. Catalog routes also work on the dashboard listener. Restrict that listener to trusted local administration. Keep access closed throughout incident handling. Preserve a protected copy of Curata and the external configuration. Treat every pre-revocation snapshot and any log containing feed URLs as sensitive.
2. Stop the service. From the same Compose project, verify the data volume before confirming revocation.

```sh
docker compose stop curata
docker compose run --rm --no-deps --entrypoint python curata -m dashboard.account revoke-feed --data-dir /data --confirm-revoke
```

3. A successful command removes the private link and pauses automatic publication. It retains your account, published homepage, catalog IDs, schedule and approved destination. If the command refuses, keep the feed isolated. Resolve any pending publication through read-only reconciliation and complete any required restore verification first. Stop the service again before retrying. Legacy direct catalog addresses have no private token to revoke. Keep those addresses isolated until the registration has been retired or migrated.
4. Back up the revoked workspace. **Restoring a backup made before revocation can reactivate the old URL.** Keep that restored instance isolated, reconcile its target and complete restore verification before revoking the link again. Never reconnect an older copy to the network as a shortcut.
5. To resume, independently verify the destination and its backup. In AIOMetadata remove only this workspace’s obsolete Curata catalog entries, after checking their IDs and any custom settings. Leave unrelated entries alone. If ownership is uncertain, stop. Curata will refuse to overwrite conflicting entries. A fresh registration can change placement or reset display options on the receiving server.
6. Start Curata with `docker compose up -d`. Restrict feed access to the approved receiver. Check the published snapshot, then choose **Integrations → AIOMetadata → Sync published homepage** and confirm. This action creates a fresh private address and resumes automatic publication after verification. Check the receiving system for the same catalog IDs, titles and ordering. Restore any intended display choices and take a new protected backup.

Revocation stops new requests to Curata with the old address. It cannot recall downloaded data. Versioned feed responses can remain in private caches for up to a year. Clear affected client, proxy and receiver caches where possible.

## Capacity and troubleshooting

For a first installation allow 4 vCPUs, 2 GiB of headroom and at least 10 GB of available persistent disk. These are planning figures. The container has a 1536 MiB limit. For constrained systems start without a library. Leave room for caches, the prior library, downloads, backups and rollback. Watch available disk and `docker stats`. Pause upgrades if a backup cannot be stored. Keep backups off the server as well.

* If the web page fails, check `docker compose ps`, `http://127.0.0.1:8765/ready`, host port availability and named-volume permissions. Curata runs as UID and GID 10001. Its data directory must be private, mode 0700. Never make it world writable.
* In **Settings → Account** change the password or sign out everywhere. For a lost password stop the service, run `docker compose run --rm --no-deps --entrypoint python curata -m dashboard.account reset-password --data-dir /data` interactively, then start it again. Substitute `revoke-sessions` to sign out all devices. Neither command can replace a lost encryption key.
* **Short or empty shelves.** Check the active tracker, the last sync and your TMDB connection. Look at **Why this shelf?** and compare the shelf overrides with its group defaults. The title count is a target. Language, region, streaming service, watched-title and duplicate filters can leave too few eligible titles. Try a smaller target or relax one optional filter in a draft, then regenerate the preview before publishing.
* **Provider credentials.** Check the selected provider and account. Reauthorize an expired connection in **Integrations**. If a provider asks you to wait, allow the cooldown to finish. Disconnecting a tracker can remove its local history. If Curata cannot unlock several saved credentials after a move, stop and check the original data volume and encryption key before reconnecting anything. Never replace a missing key with a new one.
* **Library download failed.** Keep the working library, allow time for retry and check disk space, system clock and the configured source.
* **Shelf names appear but titles are missing.** Open **Integrations → AIOMetadata → Test catalog access**. If access is blocked, [allow the catalog host](#allow-aiometadata-to-fetch-shelves), save and test again. Existing shelves can load again without republishing. Refresh the client. Curata repeats the test before new writes, including rotations. An explicit host denial stops that write before anything is sent. After fixing access, retry a stopped manual change or let the scheduler retry a due rotation.
* **Catalog access unverified.** Check the shared network, `CURATA_CATALOG_ORIGIN` and whether the AIOMetadata server and reverse proxy support `/api/proxy-manifest`. A timeout or unsupported check leaves publication available with a warning. Verify the titles in the receiving client. A saved configuration alone cannot confirm that shelves load.
* **Publication outcome unknown.** The receiver may already have accepted the change. Preserve the pre-write snapshot and use **Homepage Studio → Check publication** to read back the configuration. Avoid sending the same change again. If verification fails or the remote version has changed, keep publication paused and compare the saved configuration with the receiver. Only discard a pending attempt after confirming the write has stopped and the receiver remains at its pre-write state.
* **Verified publication with a backup warning.** Keep the pre-write snapshot and take a fresh, protected AIOMetadata backup. Repeating the publication could create another change. If only a heading looks stale, compare the receiver with the published shelf before changing anything. Some clients cache names across rotations.

## Upgrades, recovery and rollback

### Make a recoverable backup

Resolve any pending publication first. Record the running image digest, Compose project and volume names. Keep the compatible old image, Compose configuration, private environment, encryption key and a separate verified AIOMetadata backup. A full Curata archive can include the key and private account data. Store an externally supplied key separately. AIOMetadata snapshots can contain provider secrets.

**The backup destination must support hard links.** Use a protected local volume verified with the service account. Leave enough free space for the database copies and the compressed archive at the same time. Curata stages the archive beside the destination and creates the final name in one step after the file is complete. An existing name blocks the export. Choose a fresh filename for every backup and keep the previous good one.

Stop Curata before taking the cross-database checkpoint. The example uses the template's `/backup` volume.

```sh
docker compose stop curata
docker compose run --rm --no-deps --entrypoint python curata -m dashboard.backup create --data-dir /data --out /backup/pre-upgrade.tar.gz
```

If a removable drive or network share rejects hard links, create the backup on the secure local volume first. Check the command succeeded, copy the completed archive to protected offline storage and compare the SHA-256 checksums of the original and the copy. Restore from the copy as a separate check. Keep the verified local archive until the copy passes. If any step fails, pause the upgrade.

### Rehearse a restore

The example below uses the template’s named volumes and built-in encryption key. Run it from `curata-stack` while the original container is stopped and still present. It reads the local backup volume, creates a **new, empty** data volume and runs the restore with networking disabled. It leaves the original data volume untouched. If you supplied your own encryption key, also supply that same key through your protected environment.

```sh
service_id=$(docker compose ps -aq curata) &&
image_id=$(docker inspect --format '{{.Image}}' "$service_id") &&
backups=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/backup"}}{{.Name}}{{end}}{{end}}' "$service_id") &&
test -n "$backups" &&
restored=$(docker volume create) &&
echo "New restore volume $restored" &&
docker run --rm --pull never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --tmpfs /tmp:mode=1777 \
  --mount type=volume,source="$backups",target=/backup,readonly \
  --mount type=volume,source="$restored",target=/data \
  --entrypoint python "$image_id" -m dashboard.backup restore \
  --data-dir /data --from /backup/pre-upgrade.tar.gz
```

Expect a successful restore with a file count. Record the new volume name and protect it like the original. Repeat with the offline copy in a separate protected backup volume before relying on it. After a routine backup, restart the original service with `docker compose up -d --wait`.

Full restores revoke sessions and pause schedules. To check the restored workspace, use an isolated instance with its own private network and no publishing approval. In its Compose file, replace the top-level `data:` volume definition with `data: {external: true, name: RESTORED_VOLUME_NAME}` using the recorded name. Keep the service mount `data:/data`. Confirm sign-in, the draft, the published snapshot and the paused status. The archive can include library preferences and verification records. Reinstall a trusted library package separately if needed. Keep the rehearsal paused and stop it when finished.

### Upgrade or roll back

1. After a successful rehearsal, build the new release from its own clean source directory. Check the new image digest and architecture. Compare the new Compose template with your current file. In the intended project, apply required changes and update the image tag while preserving the original data and backup mounts. Run `docker compose up -d --wait` and check readiness, release, sign-in, previews, stable catalog links and rotation state. Never run two schedulers against one external configuration.
2. If rollback is needed, stop the new service first. Preserve the upgraded data for diagnosis. Use the compatible old image and a fresh restore of its matching backup in a separate empty data volume. Keep feeds isolated if the backup predates a link revocation.
3. Before resuming a restored instance, check the approved target and resolve pending changes in Studio. If the remote version or contents differ, keep schedules paused. An operator must reconcile any changes to AIOMetadata separately. Curata does not automatically overwrite them.
4. Only after verification, stop the intended service and run `docker compose run --rm --no-deps --entrypoint python curata -m dashboard.account resume --remote-verified --data-dir /data`. If the command refuses, keep publication paused. Otherwise restore the normal writable backup mount, restart only the intended instance and verify the next scheduled refresh.

## Removing the service

Resolve uncertain writes, pause synchronization and back up both Curata and AIOMetadata. Review the receiving configuration and retire only this workspace’s catalog registrations with the destination owner’s approval. Stopping Curata alone can leave broken shelves on the receiver.

Check the Compose project and use `docker compose down` to remove the service while keeping the named volumes. Leave off `--volumes`. Before any permanent deletion, verify the offline restore and identify the exact volumes and keys you intend to retire. Remove unused provider grants at the provider. Protect retained backups, snapshots and private environment files.

## Support and security reports

For an ordinary issue, use this template with invented examples. Replace personal names, titles, addresses and identifiers. Omit credentials, private links, provider responses, raw logs, screenshots of personal shelves, configuration files, archives and viewing history.

```text
Summary             [What went wrong]
Environment         [Curata release, CPU architecture, OS, Compose and browser versions]
Setup               [Standard or library tier, provider names, local or proxy access]
Steps               [Smallest reproducible sequence using synthetic data]
Expected result     [What you expected]
Observed result     [Sanitized message, approximate time and time zone]
Frequency           [Once, sometimes or every attempt]
Checks completed    [Readiness, sign-in, preview or publication verification]
```

**Report possible security issues privately.** Follow the [security policy](../SECURITY.md). If a feed link was exposed, follow the [revocation procedure](#revoking-a-compromised-catalog-link).
