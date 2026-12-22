# Curata

Curata builds a personal movie and series homepage you can publish through AIOMetadata. Arrange shelves in **Homepage Studio**, preview what will appear and decide how often each group changes.

For example, keep a favorite collection fixed, refresh a science fiction shelf every morning and let another shelf explore a different part of your taste each evening. Curata keeps each shelf’s catalog ID stable as its titles change.

## Before you start

- **One owner per instance.** Keep the dashboard private. This beta builds from source on Linux with Docker Engine 28+ and Docker Compose v2 with `--wait`. The package targets AMD64 and ARM64.
- **For new recommendations**, bring a [TMDB credential](https://developer.themoviedb.org/docs/authentication-application). You can explore the editor without one. A fresh installation has no shared catalog.
- **For personalization**, optionally take the Taste Profile quiz or connect Trakt, MDBList, PublicMetaDB or SIMKL. Standard Discovery runs locally without an AI subscription.
- **For publishing**, you need a separate AIOMetadata installation you control. Editing and previewing work without it.

## First installation

Download and extract the source for this release. Open a terminal at the root of that clean copy, alongside `Dockerfile.dashboard`. The build downloads the pinned base image and Python dependencies. Compose uses the resulting local image.

```sh
docker build -f Dockerfile.dashboard -t curata:0.14.9-rc.1 .
```

After a successful build, create a **new** sibling directory for this instance. If you already run Curata, use the [upgrade instructions](deploy/README.md#upgrades-recovery-and-rollback).

```sh
mkdir -m 700 ../curata-stack &&
cp deploy/compose.yaml ../curata-stack/compose.yaml &&
cd ../curata-stack &&
docker compose up -d --wait &&
docker compose exec curata python -m dashboard.account setup-code --data-dir /data
```

Open [Curata](http://127.0.0.1:8765/) on the Docker host. Enter the one-time code within 15 minutes, choose your username and set a password of 12–256 characters. If the server is remote, use the [SSH tunnel instructions](deploy/README.md#first-start). Keep the code private.

## Your first homepage

1. Connect TMDB during setup or under **Integrations**. Add a tracker if you want recommendations based on your viewing history.
2. In **Homepage Studio**, start with a small group of shelves and choose **Generate preview**. Try 10–20 titles per shelf. Narrow filters can leave some shelves short.
3. Compare **Proposed** with **Next rotation**. Use a fixed theme to refresh the titles around one idea or automatic themes to vary the subject.
4. When you're happy with the preview, follow the [publishing guide](deploy/README.md#network-and-publication). Publishing starts disabled. Previewing alone leaves AIOMetadata unchanged.

[Installation and backups](deploy/README.md) · [Switch configurations](deploy/README.md#switching-aiometadata-configurations) · [Get help](deploy/README.md#support-and-security-reports) · [Report a security issue](SECURITY.md)

## License and credits

Curata’s original code uses the [MIT license](LICENSE). See [data use and credits](deploy/NOTICES.md) and [dependency notices](deploy/DEPENDENCIES.md) for third-party software, data and services.

This product uses the TMDB API but is not endorsed or certified by TMDB.
