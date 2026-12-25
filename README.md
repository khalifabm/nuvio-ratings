# Pick by Rating

A personal Nuvio addon. In Discover, choose a list (All, Comedy, Horror or
Sci-Fi), then use the genre dropdown to pick a minimum rating: IMDb 6+ to 9+,
or Rotten Tomatoes critics score 60+ to 95+. Works for movies and series.
Titles are ordered by number of IMDb votes, so the best known come first.

## Setup

1. **Settings > Secrets and variables > Actions > New repository secret.**
   Name: `MDBLIST_KEY`. Value: your key from mdblist.com/preferences.
2. **Settings > Pages > Source: GitHub Actions.**
3. **Actions > Update rating lists > Run workflow.** After that it runs daily.
4. In Nuvio, add `https://YOUR-USERNAME.github.io/nuvio-ratings/manifest.json`
   under Addons.

Without the key, only the IMDb choices are built. If you add the key later, run
the workflow again, then remove and re-add the addon in Nuvio.

To change the steps, genres or vote minimums, edit the settings at the top of
`build.py`. Remove and re-add the addon after changing steps or genres.

## Data

Information courtesy of IMDb (https://www.imdb.com). Used with permission.
IMDb's files are for personal, non-commercial use. Rotten Tomatoes scores come
from MDBList. The published lists don't include the scores themselves.
