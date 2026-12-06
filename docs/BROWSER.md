# Photo browser

Phase 6 adds a dedicated photo browser to Photocull. The review workflow keeps its existing entry points. The browser serves the same catalogs and media, including when the library is split into one catalog per year. The source tree stays read-only. Ratings, tags, albums and other browser edits live in SQLite. XMP still requires an explicit export.

## Delivery plan

Each row is a reviewable pull request. Stack unfinished branches and retarget after their dependencies merge. Start from `d337a9a`. Keep the browser API and UI in `photocull/api/browse.py`, `photocull/db/browse.py` and `frontend/src/browser/` respectively. Upgrade data in place with the existing migration mechanism.

| PR | Scope | Acceptance |
| --- | --- | --- |
| 6A · Timeline | Cross-library catalog, cursor feed, year/month/day navigation, virtualized justified grid, density and library controls, URL history, Japanese and English browser shell | Equal-time entries paginate without gaps across catalogs. A month jump works without fetching intervening pages. Desktop and 375 px mobile work with keyboard and touch. The existing review view still opens and handles its shortcuts. |
| 6B · Derivatives and delivery | Extend the preview worker, responsive stills and placeholders, video proxies, original downloads, immutable URLs, location policy, two cache tiers, reverse proxy examples | Exercise HEIF, RAW, video posters, metadata stripping, per-operation overrides, orientation, ICC, eviction and recovery. Verify conditional requests, Range, proxy and direct API delivery. Review storage measurements and migration. Inspect the grid with the new media. |
| 6C · Viewer | Fullscreen stills and video, progressive loading, gestures, keyboard, zoom, slideshow, metadata, faces and highlights | Exercise keyboard and touch paths, slow or failed media, source cropping and rotations, and synchronous URL navigation. Inspect screenshots at mobile and desktop sizes. |
| 6D.1 · Filters and labels | Cross-library filters and facets, favorites, user tags, and link replay | Verify the correlation between assigned tags and matches, combined filters, and metadata-only edits. |
| 6D.2 · Collections and organization | Manual and smart albums, batch selection and edits, archive handoff and album membership in the viewer | Test bulk retries, cross-library membership, stored filters, and mixed-library selection in Playwright. |
| 6D.3 · Semantic discovery | Japanese and English natural-language search and similar-photo discovery across libraries | Use the existing worker inference queue and verify that ranking combines results from the selected catalogs. |
| 6D.4 · Discovery views | Dedicated people, tags, places, days/trips, and recent additions | Reuse indexed facets and stories, keep full URL navigation, and check incremental loading. |
| 6E · Offline and release | PWA, adaptive network preferences, browser accessibility and compatibility, performance gates, end-to-end documentation | Verify installation and offline replay with a bounded cache and no client credentials. Confirm the complete profile on mobile and desktop and build the deployment images. |

Before each PR, review the full diff, test edge cases and inspect Playwright screenshots on mobile and desktop. Keep the docs in sync with the shipped behavior. Run Ruff, pytest, frontend lint, build and Playwright, then push and watch CI. Pull requests remain open for user review.

## Using the timeline

Open **Photo browser** in the Photocull header. The default scope includes every configured library. Narrow it with the library selector. Use **Jump to month** or the right-hand scrubber to start at a month and continue into earlier photos. The photos in each row keep their aspect ratios. Use **Grid density** to change how many appear per row. The browser follows the device's color scheme. Choose English or Japanese in its header.

Tab into the grid and use the arrow keys to move between thumbnails. Enter opens a preview. Left and Right step through the loaded photos, and Escape closes the preview. Listings and photo previews have shareable URLs. Use **Refresh timeline** after a scan or to update pending thumbnails. For a video, choose a quality and select **Play video**. **Share or download** opens delivery options, with an original-file link when the server enables it.

## Viewer

| Action | Keyboard | Touch or pointer |
| --- | --- | --- |
| Previous or next | Left or Right | Swipe horizontally from fit view or use the arrow buttons |
| Fullscreen | F | Fullscreen button |
| Photo information | I | Information button |
| Zoom or pan | Plus or Minus for zoom | Pinch, double tap and drag |
| Rate or clear the rating | 1–5 or 0 | Stars in the information panel |
| Close | Escape | Close button |

The viewer paints the placeholder and thumbnail while the fit image loads. It uses the native JPEG for supported zoom requests. Automatic full-resolution requests and neighbor thumbnail preloading pause on a connection marked slow or Save-Data. Use the **100%** control to request full resolution explicitly. Slideshow settings include interval, random order and a fade that honors the device's reduced-motion setting.

The information panel reads existing scores, automatic tags and face group names. Toggle face boxes to see their location in the image. Video highlights from the analysis stage seek the same playback proxy, and the position carries over when changing quality. The worker reads lens, shutter time, aperture, focal length and ISO alongside the existing capture time, camera and GPS fields. The upgrade queues existing completed EXIF jobs to populate the new fields. Camera files are opened read-only. [Exiv2 tag reference](https://exiv2.org/tags.html)

## Filters and labels

**Filters → Shooting day** opens a calendar for a single capture day. Enable **Date range** to enter separate inclusive bounds. The day selection follows the same URL, album and library rules as other filters.

**Filters** combines media type, favorites, manual and automatic flags, tags, people, camera, lens, place, capture dates, ratings, sharpness and aesthetic score. The browser loads choices and their counts from the selected library scope when the filter dialog opens. Places come from indexed story locations when available. Filters live in the URL and apply across all libraries by default. The month scrubber jumps within the library calendar and shows the matching photos at or before the chosen month.

Open a photo's information panel to toggle its favorite or edit user tags. Favorites and user tags live in SQLite, so edits require neither a sidecar nor a writable photo directory. Tag matching folds case and normalizes Unicode. A user tag remains independent of an automatic tag with the same text. Select either tag in the panel to browse its matches.

The timeline API binds every filter value as a query parameter and includes a fingerprint of the filter scope in the page cursor. The API accepts `auto:<key>` or `user:<name>` as a tag. A named person can match across catalogs using `name:<name>`. Use `id:<library>:<id>` for a specific cluster. `GET /api/browse/facets` returns available choices. Each library contributes up to 250 entries per bounded facet before merging, so less common values can be absent from the suggestions. A filter with a known stored value still searches the full catalog. Per-photo label edits use `PATCH /api/browse/{library}/assets/{id}/labels`.

## Catalog and navigation

Use a bounded keyset query against each selected library's SQLite catalog, then merge the sorted results in the API. Order newest capture day and time first, followed by descending library name and asset ID for equal timestamps. Within a day, photos without a capture time come after those with one. A cursor carries the sort key and the selected scope. Each catalog keeps an index for the same order so late pages can seek instead of scanning an offset. Month jumps use a date bound with the same feed. Measure the approach with 100,000 synthetic assets across nine libraries before considering a second index.

Use the History API for browser routing and lazy-load each view. Virtualize justified rows against the viewport. Keep one thumbnail in the Tab order and support arrow-key movement among photos. Load extra pages from the scroll boundary. Offer month selection through a menu and the timeline scrubber.

`GET /api/browse/timeline` accepts `library`, `month` (YYYY-MM), `limit` (1–120, default 72) and an opaque `cursor` returned by the prior page. Keep the same library and month when continuing a page. `GET /api/browse/months` returns the occupied months in the selected library or across all libraries. The feed reflects the live catalogs. Indexing can add photos or update capture dates during a browse session, so refresh to see those changes from the top.

## Albums and batch organization

Albums appear in **Albums**. A manual album can contain photos and videos from any configured library. In a filtered timeline, **New album** starts with the smart album option and saves the current filters and library scope. Use **Edit saved filters** inside a smart album to change the query. Both kinds have links that reopen after a reload. Manual album membership appears in photo information. Editing or deleting an album changes the catalog only.

Enter **Select photos** or hold a thumbnail on a touchscreen. Shift-click or Shift plus an arrow key extends the selection from the last individually selected item. Apply ratings, favorites, user tags or manual album membership to up to 200 loaded items at a time. **Export selection** opens the existing archive planner in export-only mode with the selected IDs for that library. The planner keeps the selected IDs fixed and writes to the configured export directory. For mixed selections open the planner for each labeled library. The export still goes through the existing preview and confirmation.

The SQLite file `<state>/browser.db` holds album names and revisions, stored filters and manual membership keys of `(library, asset_id)`. Back it up with catalog state. Manual membership changes are atomic in this file, and repeat adds/removals are idempotent. Members that leave the active catalog disappear from the gallery. A membership remains saved if its asset becomes active again. A rename or saved filter edit uses an expected revision. Timeline pagination binds cursors to the album and filter revision. Selected tag, favorite and rating edits commit per library. Batch ratings require the revision captured at selection for each photo. A stale revision rejects the entire edit in that library and the UI asks the user to select again. Other libraries can still commit independently.

## Derivatives and playback

The browser's `picture` elements choose AVIF, WebP or JPEG and provide intrinsic widths to match the layout and device pixel ratio. Grid variants use 256 and 512 px long edges. Fit variants use 1280, 1920 and 2560 px. The native JPEG preserves all decoded pixels and is available on demand. RAW native resolution is the resolution of the embedded JPEG or, when absent, the existing half-size demosaic. Video grid and fit images use the shared poster frame. The timeline includes the BlurHash when a derivative has generated one. The original JPEG URLs remain available to the review workflow and as the browser's fallback while a derivative is pending.

The worker shares the existing decoder. It applies orientation, converts ICC-tagged input to sRGB and embeds a compact sRGB ICC profile. It also handles NCLX Display P3 with the sRGB transfer function. For untagged or malformed profiles it assumes sRGB after decoding to RGB. Wide-gamut source colors outside sRGB are clipped. Grid, fit, native zoom, posters and playback proxies carry no source EXIF, XMP or GPS. Browser and worker use a small BlurHash library on each side. Color profiles are CC0 and pinned. [Compact ICC Profiles](https://github.com/saucecontrol/Compact-ICC-Profiles/tree/bdd84663061bc4ae95ca70decff54f581e27f702)

With **Original video streaming** enabled, **Play video** opens the original in the browser's video player. The browser requests byte ranges for playback and seeking. The API serves those bytes directly from the source and tells nginx to disable upstream response buffering for this stream. Playback speed depends on the source bitrate and the connection, and the browser must support the source format. If original playback fails and derivatives are enabled, **Play compatibility version** switches to the rendered video.

With original streaming disabled, **Play video** uses rendered video. Cataloged videos with a known duration of up to 24 hours use adaptive HLS with four-second segments. Each request queues only its segment at the requested quality. The worker seeks in the read-only source, encodes H.264/AAC with one encoder thread, strips source metadata, and atomically publishes the segment to the large cache. Another viewer can reuse the same segment. An occupied worker queue can delay the first segment.

Auto starts with 360p (400 kb/s video, 48 kb/s audio), with 480p and 720p available as throughput permits. When the browser reports data saver or a constrained connection, Auto requests the 360p playlist. Safari can use native HLS; the on-demand hls.js light player uses Media Source Extensions on supported browsers, with a small forward buffer. Devices without supported HLS playback and videos without a usable duration use the existing fast-start MP4 proxies. Clean downloads continue to use complete MP4 files. Original downloads are separate authenticated requests with Unicode filenames and byte ranges. Original video streaming and original downloads each have their own setting and are off by default. Bulk export still uses the existing archive and ZIP workflows.

The versioned URL is `/api/libraries/{library}/assets/{id}/media/{variant}/{source_sha256}-{recipe}`. The recipe identifies the encoder settings and implementation revision. Files are private and immutable for one year. A request for a missing file queues work in the catalog and returns `202` with `Retry-After`. The worker deduplicates requests and encodes multiple requested stills from one decode. Explicit requests take priority over warm-up. The worker uses one low-priority execution slot for derivatives, and starts new derivative jobs after scans. A warm-up pass uses recent photos and dates represented in recent cache access, and stops when the hot tier reaches 80% of its limit. Once a proxy exists the API or nginx serves it directly with conditional and range requests.

## Location information in shared and exported media

`browser.strip_location` sets the default for shared media, rendered downloads, trip reports, Archive copies and export renames, and keeper copies or ZIPs. It defaults to `true` and can be set in YAML or overridden by `PHOTOCULL_BROWSER_STRIP_LOCATION`. Each operation accepts an explicit `include_location` override. Browser derivatives are location-free, while original playback enabled by the administrator can carry the source location metadata. Archive binds the resolved choice to its preview, confirmation and job. Keeper previews show likely skips by file format and carry the selected policy into the queued export. The viewer warns that original files can contain location metadata.

| Operation | Exclude location | Include location |
| --- | --- | --- |
| Shared link or rendered download | A clean JPEG up to 2560 px or a 720p H.264/AAC MP4 | Same media with source coordinates when available. JPEG uses GPS EXIF and MP4 uses QuickTime location. |
| Original download or streaming | Omitted and false flags are rejected | Requires `include_location=true` and delivers the original bytes and original metadata. Original downloads and original streaming retain their separate, default-off permissions. |
| Keeper ZIP or folder export | Verified metadata-only removal in the same format. Requested XMP sidecars are cleaned as well. | Original media bytes and optional existing XMP sidecars. |
| Archive copy or export rename | The same verified removal, including existing XMP sidecars. | Original media bytes and existing sidecar behavior. |
| Trip report | Generic section and photo labels, without indexed place names or coordinates. | Indexed place names or coordinates when available. |
| Archive conversion export | Requested conversion format, with source descriptive metadata and sidecars omitted. DNG retains verified raw samples and omits embedded previews. Video retains audio and moving-picture tracks. | Existing verified metadata-preservation workflow. |

Only the worker reads GPS or encodes files. The delivery API accepts `GET` and `HEAD` on `/api/libraries/{library}/assets/{id}/delivery/{version}?action=share|download&include_location=true|false`. It serves generated data after the usual catalog and authentication checks. Shared links pin the flag and source version and require access to the same Photocull instance. The existing photo-page URL opens the authenticated catalog viewer and its metadata panel. Trip reports use metadata-free thumbnails and are served with `private, no-store`. A policy change does not alter files already downloaded or reports already generated.

The cache keys encode both the source version and the location class. Clean delivery reuses the same verified fit JPEG or playback proxy as ordinary browsing. GPS-bearing JPEG and MP4 use distinct keys and can be requested only through the delivery endpoint. This keeps the browser's normal immutable URLs safe regardless of the configured policy and avoids duplicating clean artifacts. Delivery responses set `Cache-Control: private, no-store` and bypass the immutable nginx locations. The worker's GPS-bearing files are owner-only and count toward the large-tier limit. Run the API and worker under the same UID, as in the deployment examples. The offline cache must exclude delivery, original and export routes. [Archive location removal](ARCHIVE.md#location-information-in-exports) lists the supported formats and verification rules. [ExifTool metadata removal notes](https://exiftool.org/faq.html)

## Cache configuration and migration

| YAML under `derivatives` | Default | Purpose |
| --- | --- | --- |
| `enabled` | `true` | Enables the new worker and serving routes |
| `hot_dir`, `hot_mib` | `<state>/derivatives/hot`, 1536 MiB | Grid variants |
| `large_dir`, `large_mib` | `<state>/derivatives/large`, 4096 MiB | Fit, native and video variants |
| `prewarm` | 64 | Candidate photos per library for the newest captures and the most viewed recent day. Use zero to disable. |
| `avif_quality`, `webp_quality`, `jpeg_quality` | 58, 80, 86 | Image encoder quality |
| `original_download`, `original_streaming` | `false`, `false` | Permit original file download or playback |
| `accel_redirect` | `false` | Hand versioned cache files to nginx via its internal locations |

Use the same paths and encoder settings on API and worker. The `PHOTOCULL_DERIVATIVES_*` environment settings are listed in `.env.example`. Configure cache paths outside media and export directories. The API and worker resolve configured cache and state paths at startup, then reject symlinks below those resolved roots. The state directory must also be outside all configured media roots. With 13 GiB of free SSD space, keep the hot tier on SSD and configure the large tier to a dedicated HDD directory such as `/srv/photocull-cache-hdd`. The two limits apply across all catalogs. Each artifact can use at most one eighth of its tier’s budget. The API batches access timestamps every 10 seconds. The worker evicts the least recently accessed files across libraries, and evicted files can be regenerated. Allow free space for one in-progress encode and the existing JPEG cache. `/api/health` reports the API recipe and the live worker recipe for each library. A mismatch returns a retryable 503 for uncached derivatives and is logged. Check that both services use the same release and encoder settings.

The upgrade retains existing 320 px thumbnails, 1600 px detail crops and 2560 px fit JPEGs at their existing paths for review, fallback, ML and reports. They continue to use the existing stale-source cleanup. New still variants decode from the source on demand to avoid JPEG re-encoding and correct the input color. Video variants can reuse the existing 2560 px poster. After a cache directory move, requests regenerate missing files at the new location. An old derivative cache root can be cleared after both services point to the new location.

Nine generated stills (3200–3840 px long edge, with varied detail) measured 9.8–48.6 KiB per photo for all six grid files, with a 17.5 KiB median, and 0.48–6.27 MiB for the complete fit set, with a 3.57 MiB median. At 16,000 stills this extrapolates to 0.27 GiB hot and 55.9 GiB large at the medians, before video, native JPEGs and the legacy cache. The texture mix and encoder settings affect these figures. Two proxies need at most about 22.6 MB per minute at their configured caps, before container overhead. The cache normally stores the variants clients request rather than every combination. Reproduce the still estimate with `uv run --locked --extra worker python -m scripts.benchmark_derivatives`.

### Back up catalogs before upgrading

1. Stop the worker and API to capture a consistent set of catalogs. Save each `<state>/libraries/<library>/index.db` and any `<state>/browser.db` to separate storage, preserving the relative paths. After creating each destination directory, run `sqlite3 "$state/libraries/$library/index.db" ".backup '$backup/libraries/$library/index.db'"` for each library. For collections, run `sqlite3 "$state/browser.db" ".backup '$backup/browser.db'"` if that database exists. Verify that each backup opens and `PRAGMA quick_check` returns `ok`. SQLite’s backup includes committed data that is still in the WAL.
2. Start the upgraded release. Numbered migrations 0023–0026 run in each library catalog across the stack. Migration 0024 adds derivative tables and indexes. Budget space for database backups and migration writes. The EXIF backfill in 0025 queues active photos for reindexing, so monitor the queue and postpone a large upgrade if the maintenance window is short. Collections use a separate `browser_0001` migration for `browser.db`.
3. Migration 0029 records skipped keeper exports and their reasons. It adds a default-zero count to existing transfer records and creates a separate table for details.
4. To roll back, stop both services, restore the pre-upgrade databases in their original layout, and start the corresponding earlier release. These migrations run forward only. Keep any exports you need separately.

## nginx and deployment

For Compose, pre-create the host cache directories, make them writable to the worker, and apply `deploy/compose.browser.example.yml` with the base Compose file. The override mounts the two roots read-only in the API and proxy and enables X-Accel-Redirect. For host nginx, match the `alias` paths in `deploy/systemd/nginx-photocull.conf` to the canonical cache paths. Grant nginx read and traverse permissions for those roots. Add a systemd drop-in with `ReadWritePaths=/srv/photocull-cache-hdd` for the worker when using that HDD path. Keep the existing IP rules and token injection. Put the same accepted DNS names and IP addresses in the nginx Host guard and `server.allowed_hosts` or `PHOTOCULL_ALLOWED_HOSTS`. For CT 223 the intended list is `photocull.dian.0am.jp,192.168.2.123,localhost,127.0.0.1`. Use hostnames and IP addresses without ports. An empty API list retains prior Host handling. The Host check covers reads as well as writes.

Nginx reserves `/_photocull/` for internal delivery and refuses symlinks in both cache trees. The public `/api/` routes go through the shared API authentication middleware. Host nginx injects the configured token and overwrites any client-supplied token header. The deployment examples mount or protect the photo library as read-only by default. nginx serves the resulting file with sendfile, ETag, Last-Modified, 304 and Range support. To serve directly with FastAPI, leave `accel_redirect` off. The nginx example enables gzip for JSON and UI assets. Test the configuration with `nginx -t` before reloading.

## Performance budgets

| Check | Budget and measurement |
| --- | --- |
| Initial JavaScript | At most 200 KiB gzipped for the main and browser entry chunks and their static dependencies. Check the build in CI. |
| Grid API | Warm p95 below 100 ms for 72 results using 100,000 synthetic assets across nine libraries. Mix first pages, cursor seeks, month jumps, representative filters, and manual and smart albums. Record local and CI baselines. |
| First thumbnail | Under 3 s with a warm server cache, 375 px viewport, 400 kb/s down, 400 kb/s up and 150 ms latency. Use the Playwright Chromium network profile and record the environment. |
| Grid scrolling | Bound mounted rows to viewport plus overscan. Sample animation frames during a sustained scroll and target a median frame interval of 16.7 ms on a 60 Hz display. |
| API isolation | Keep the existing API dependency-import guard. Verify that catalog reads and media requests do not load decoders, FFmpeg or ML libraries. |

Run `uv run --locked python -m scripts.benchmark_browser` for the API gate. The program uses nine SQLite databases, measures the HTTP response and JSON parsing in FastAPI's test client, and reports first-page, month-jump and cursor samples. Run `npm run build && node e2e/check-bundle.mjs` from `frontend` for the gzip budget. The build manifest identifies the initial entry points and their static imports.

Phase 6C's local slow-link baseline was 3.75 s median across three fresh Chromium contexts through gzip-enabled nginx. These runs used a warmed 512 px AVIF and a new browser HTTP cache per run. Phase 6E includes improving the cold navigation path and gating the three-second target.

## Authentication and offline

Open Photocull over HTTPS (or localhost for development). Choose **Install app** in a supported desktop/Android browser, or **Share → Add to Home Screen** in Safari on iOS. The installed app opens the photo browser in its own window. The manifest provides 192 px and 512 px icons and a maskable icon; iOS uses a 180 px touch icon. A lost connection on launch shows a retry page. The service worker does not put photos, API responses or tokens into Cache Storage.

The browser inherits the API's shared authentication and uses same-origin requests through nginx. It stores no tokens. Offline browsing will be opt-in, with a clear-data control and recent thumbnail eviction. External map tiles stay off by default. Browse by indexed place names with or without a map.
