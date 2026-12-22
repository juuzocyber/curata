# Curata

Curata works with AIOMetadata to give you a personalized, Netflix-style home screen in Odin. It uses your watch history to recommend movies and TV shows. You choose which shelves appear, how they’re arranged and how often they refresh.

For example, you can keep **Family Favorites** just as it is, refresh **Because You Watched Dune** every day and get a new lineup of **Crime Thrillers** every week. Preview everything in **Homepage Studio** before you publish it to Odin.

[Before you start](#before-you-start) · [Install with Docker](#first-installation) · [Screenshots](#homepage-studio) · [Your first homepage](#your-first-homepage)

## Before you start

- **One owner per instance.** Keep the dashboard private. This beta builds from source on Linux with Docker Engine 28+ and Docker Compose v2 with `--wait`. Docker installs on AMD64 and ARM64 are still unverified.
- **For new recommendations**, bring a [TMDB credential](https://developer.themoviedb.org/docs/authentication-application). You can explore the editor without one. A fresh installation has no shared catalog.
- **For personalization**, optionally take the Taste Profile quiz or connect Trakt, MDBList, PublicMetaDB or SIMKL. Standard Discovery runs locally without an AI subscription.
- **For publishing**, you need a separate AIOMetadata installation you control. With the default Docker network and AIOMetadata 4.1 or later, [allow the private host `curata` and test catalog access](deploy/README.md#allow-aiometadata-to-fetch-shelves). Editing and previewing work without AIOMetadata.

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

## Homepage Studio

[![Homepage Studio with two rotating shelves, Because You Watched Dune and Something Is Off Here, beside the editable homepage structure](docs/screenshots/homepage-studio.png)](docs/screenshots/homepage-studio.png)

*These screenshots use a fictional profile and sample recommendations.*

## Compare rotations

Preview the next refresh before it goes live. Here, **Because You Watched Dune** becomes **The Case That Never Closed**. The shelf keeps its catalog ID while its name and titles change.

[![Curata compares Arrival, Blade Runner 2049 and Interstellar with Prisoners, Zodiac and Se7en in the next rotation](docs/screenshots/compare-rotations.png)](docs/screenshots/compare-rotations.png)

## Taste Profile

See which titles and genres shape your picks. Answer optional questions to fine-tune your recommendations, with or without a tracker.

[![Taste Profile showing five influential titles, top genres, viewing history and progress through the optional questions](docs/screenshots/taste-profile.png)](docs/screenshots/taste-profile.png)

## Custom shelf mix

Choose genres for some shelves and leave the rest to Curata. In this group, three shelves are reserved for crime movies, mystery series and science fiction. The fourth is a surprise.

[![Custom shelf mix with movie and series choices, three assigned genres and one Surprise me shelf](docs/screenshots/shelf-mix.png)](docs/screenshots/shelf-mix.png)

## Title details and feedback

Open a title to see why Curata picked it. Here, *Arrival* and *Dune* share a director. Choose **More like this** to guide future picks or **Doesn’t belong here** to adjust just this shelf.

<p align="center">
  <a href="docs/screenshots/title-details.png"><img src="docs/screenshots/title-details.png" width="655" alt="Arrival title details showing the connection to Dune through director Denis Villeneuve and five feedback options"></a>
</p>

## Your first homepage

1. Connect TMDB during setup or under **Integrations**. Add a tracker if you want recommendations based on your viewing history.
2. In **Homepage Studio**, start with a small group of shelves and choose **Generate preview**. Try 10–20 titles per shelf. Narrow filters can leave some shelves short.
3. Compare **Proposed** with **Next rotation**. Use a fixed theme to refresh the titles around one idea or automatic themes to vary the subject.
4. When you're happy with the preview, follow the [publishing guide](deploy/README.md#network-and-publication). Publishing starts disabled. Previewing alone leaves AIOMetadata unchanged.

[Installation and backups](deploy/README.md) · [Switch configurations](deploy/README.md#switching-aiometadata-configurations) · [Get help](deploy/README.md#support-and-security-reports) · [Report a security issue](SECURITY.md)

## License and credits

Curata’s original code uses the [MIT license](LICENSE). See [data use and credits](deploy/NOTICES.md) and [dependency notices](deploy/DEPENDENCIES.md) for third-party software, data and services.

This product uses the TMDB API but is not endorsed or certified by TMDB.
