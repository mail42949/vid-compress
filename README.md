# vid-compress

Small tool that makes low-size copies of big videos for a private website.

Every few minutes a GitHub Actions workflow asks the site for the next video, downloads it, re-encodes it to roughly 30 MB with ffmpeg and uploads the result back. Nothing is stored in this repository; secrets live only in the repository's Actions secrets, and file names/URLs are masked in logs.
