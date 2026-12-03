# ios-runner

Tracks Roblox's official App Store metadata hourly and archives each new version in GitHub Releases. No API keys or packages.

Run `python archive.py` with Python 3.11+. Inspect an existing IPA with `python archive.py --inspect-only --ipa Roblox.ipa`, or verify it against the current store version with `python archive.py --ipa Roblox.ipa`.

`python archive.py --download` accepts your authenticated Apple download URL through `APPLE_DOWNLOAD_URL`. This does not perform Apple sign-in or decrypt IPAs. The scheduled workflow publishes metadata only; local IPAs and account information are not uploaded.
