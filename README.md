# vid-compress

Small tool that makes low-size copies of big videos for a private website.

Every few minutes a GitHub Actions workflow asks the site for the next video, downloads it, re-encodes it to roughly 30 MB with ffmpeg and uploads the result back. Nothing is stored in this repository; secrets live only in the repository's Actions secrets, and file names/URLs are masked in logs.

## soroodia-fetch

A second small workflow (`soroodia-fetch.yml`) for another private site: every 5 minutes it asks the site for a pending link, downloads it, makes a ~30 MB copy (or an mp3 for audio) with ffmpeg and uploads it to the site's download host. It needs one secret, `SOROODIA_FETCH_TOKEN`; nothing sensitive is stored in this repository or printed in logs.
