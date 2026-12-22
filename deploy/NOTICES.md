# Data use and credits

Curata stores owner authentication, encrypted connections, drafts, cached preferences, recommendations and published state locally. Anyone with the encryption key and databases can potentially recover connection secrets. Use restricted filesystem access and encrypted backups. Treat the feed URL as a private bearer link. Keep backups and logs private. Removing an integration cannot recall a previously shared link or an external configuration.

Connected providers receive requests for the selected features. TMDB receives metadata, search and trailer lookups. Artwork may load directly from its image service. Trakt, MDBList, PublicMetaDB and SIMKL can provide viewing activity when connected. Available signals vary by tracker and account. Check the sync summary for imported data. Switching the active tracker can leave other connections stored. Disconnect any you no longer need.

Playing a trailer connects your browser to YouTube or Vimeo. Playback can start after a countdown by default. To require a click, choose **Settings → Trailers → Autoplay → Off** in each browser. The browser stores these preferences separately from your server backup. Third-party players may show ads.

A configured library host sees download requests, including the requesting IP and chosen tier. AIOMetadata receives published catalogs and can fetch catalog feeds. The Standard workflow needs no hosted inference service. Experimental AI is disabled in this template.

## TMDB

This product uses the TMDB API but is not endorsed or certified by TMDB.

See **Integrations → TMDB → Credits** for the primary long mark and attribution. Review [TMDB’s API requirements](https://developer.themoviedb.org/docs/faq) and [brand guidelines](https://www.themoviedb.org/about/logos-attribution?language=en-US). The non-commercial API terms and any commercial permissions are independent of Curata’s software license.

## Software and data

Curata’s original code is covered by the [MIT license](../LICENSE). Credit goes to Curata contributors. The included Inter font carries its [font license](../dashboard/web/assets/inter-license.txt). The [dependency index](DEPENDENCIES.md) lists package versions and notice locations. Upstream software, provider accounts, marks, metadata and artwork remain subject to their respective terms.

This source release includes shelf-selection rules. It excludes provider credentials, user data, demonstration posters, discovery packages, derived story datasets, models and embeddings.
