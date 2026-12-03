import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile


APP_ID = 431946152
BUNDLE = "com.roblox.robloxmobile"


def lookup(country):
    if not re.fullmatch(r"[a-z]{2}", country):
        raise ValueError("Country must be a two-letter App Store region")
    url = f"https://itunes.apple.com/lookup?id={APP_ID}&country={country}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                data = response.read(4 * 1024 * 1024 + 1)
            if len(data) > 4 * 1024 * 1024:
                raise ValueError("App Store response is too large")
            result = json.loads(data)
            if not isinstance(result, dict) or not isinstance(result.get("results"), list):
                raise ValueError("App Store returned an invalid lookup response")
            matches = [app for app in result["results"] if isinstance(app, dict) and app.get("trackId") == APP_ID and app.get("bundleId") == BUNDLE]
            if len(matches) != 1:
                raise ValueError("Roblox was not found in this App Store region")
            app = matches[0]
            if not isinstance(app.get("version"), str) or not re.fullmatch(r"\d+(?:\.\d+){1,3}", app["version"]):
                raise ValueError("App Store returned an invalid version")
            size = int(app.get("fileSizeBytes", 0))
            if size <= 0 or not app.get("sellerName") or not app.get("currentVersionReleaseDate"):
                raise ValueError("App Store returned incomplete app metadata")
            return {
                "appId": APP_ID, "bundleId": BUNDLE, "version": app["version"],
                "size": size, "offeredBy": app["sellerName"],
                "minimumOsVersion": app.get("minimumOsVersion", ""),
                "updatedOn": app["currentVersionReleaseDate"], "country": country,
                "source": url,
            }
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f"App Store lookup failed: HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise RuntimeError("App Store lookup connection failed") from None
        time.sleep(2 ** attempt)
    raise RuntimeError("App Store lookup failed")


def inspect_ipa(filename, expected_version=None):
    with zipfile.ZipFile(filename) as archive:
        candidates = [entry for entry in archive.infolist()
                      if re.fullmatch(r"Payload/[^/]+\.app/Info\.plist", entry.filename)]
        if len(candidates) != 1 or candidates[0].file_size > 4 * 1024 * 1024:
            raise ValueError("IPA must contain one app Info.plist")
        info = plistlib.loads(archive.read(candidates[0]))
        if not isinstance(info, dict):
            raise ValueError("IPA Info.plist must be a dictionary")
        version = info.get("CFBundleShortVersionString")
        build = info.get("CFBundleVersion")
        if info.get("CFBundleIdentifier") != BUNDLE:
            raise ValueError("IPA is not the Roblox iOS app")
        if not isinstance(version, str) or not re.fullmatch(r"\d+(?:\.\d+){1,3}", version):
            raise ValueError("IPA contains an invalid version")
        if expected_version and version != expected_version:
            raise ValueError("IPA version does not match the App Store version")
        if not isinstance(build, str) or not re.fullmatch(r"\d+(?:\.\d+)*", build):
            raise ValueError("IPA contains an invalid build number")
    with filename.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "version": version, "build": build, "bundleId": BUNDLE,
        "minimumOsVersion": info.get("MinimumOSVersion", ""),
        "filename": filename.name, "size": filename.stat().st_size, "sha256": checksum,
    }


def download(url, destination, expected_version=None):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or not any(
            parsed.hostname.endswith(suffix) for suffix in (".apple.com", ".itunes.com", ".mzstatic.com")):
        raise ValueError("APPLE_DOWNLOAD_URL must be a signed HTTPS download URL from Apple")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".ipa.part")
    try:
        try:
            with urllib.request.urlopen(url, timeout=120) as response, temporary.open("wb") as stream:
                while chunk := response.read(1024 * 1024):
                    stream.write(chunk)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            raise RuntimeError("Apple IPA download failed; the signed URL may have expired") from None
        inspect_ipa(temporary, expected_version)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(filename, data):
    filename.parent.mkdir(parents=True, exist_ok=True)
    temporary = filename.with_suffix(filename.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(filename)


def main():
    parser = argparse.ArgumentParser(description="Track Roblox on Apple's App Store and inspect local IPAs")
    parser.add_argument("--country", default="us")
    parser.add_argument("--output", type=Path, default=Path("archive"))
    parser.add_argument("--ipa", type=Path)
    parser.add_argument("--download", action="store_true", help="Download using the APPLE_DOWNLOAD_URL environment variable")
    parser.add_argument("--inspect-only", action="store_true", help="Inspect --ipa without looking up the current App Store version")
    args = parser.parse_args()
    if args.ipa and args.download:
        parser.error("Use either --ipa or --download")
    if args.inspect_only and (not args.ipa or args.download):
        parser.error("--inspect-only requires --ipa")
    if args.inspect_only:
        metadata = inspect_ipa(args.ipa)
    else:
        metadata = lookup(args.country)
        ipa = args.ipa
        if args.download:
            url = os.environ.get("APPLE_DOWNLOAD_URL", "")
            if not url:
                parser.error("Set APPLE_DOWNLOAD_URL to your authenticated Apple download URL")
            ipa = args.output / f"Roblox-{metadata['version']}.ipa"
            download(url, ipa, metadata["version"])
        if ipa:
            metadata["ipa"] = inspect_ipa(ipa, metadata["version"])
    write_json(args.output / "manifest.json", metadata)
    if not args.inspect_only:
        rows = [("Version name", metadata["version"]), ("Size", f"{metadata['size'] / 1_000_000:.2f} MB"),
                ("Offered by", metadata["offeredBy"]), ("Requires", f"iOS {metadata['minimumOsVersion']}+")]
        escape = lambda value: str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|").replace("\n", " ")
        notes = "| Field | Value |\n| --- | --- |\n" + "".join(f"| {key} | {escape(value)} |\n" for key, value in rows)
        (args.output / "release-notes.md").write_text(notes, encoding="utf-8")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
            stream.write(f"version={metadata['version']}\n")
    print(f"Saved Roblox iOS {metadata['version']} metadata to {args.output}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile, plistlib.InvalidFileException) as error:
        print(f"iOS archive: {error}", file=sys.stderr)
        sys.exit(1)
