"""Calculate and synchronize the next ChannelButler release version."""

import argparse
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[1]
NUMBER = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
TAG = re.compile(rf"v({NUMBER})")
FIELDS = {
    "app/config.py": (r'^APP_VERSION = "',),
    "web/package.json": (r'^  "version": "',),
    "web/package-lock.json": (
        r'^  "version": "',
        r'^    "": \{\n      "name": "channelbutler-web",\n      "version": "',
    ),
    "docker-compose.yml": (r"^\s+image: \$\{CHANNELBUTLER_IMAGE:-iptv-channelbutler:",),
    ".env.example": (r"^# CHANNELBUTLER_IMAGE=ghcr\.io/heavenke/iptv_channelbutler:",),
    "README.md": (r"`CHANNELBUTLER_IMAGE=ghcr\.io/heavenke/iptv_channelbutler:",),
}


def parse_tag(value):
    match = TAG.fullmatch(value)
    if match is None:
        raise argparse.ArgumentTypeError("use a release tag such as v2.1.2")
    return tuple(map(int, match[1].split(".")))


def version_text(version):
    return ".".join(map(str, version))


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).splitlines()


def next_base(current_version):
    local = git("tag", "--list", "v*")
    remote = git("ls-remote", "--tags", "--refs", "origin", "refs/tags/v*")
    remote_tags = [line.split("\t", 1)[1].removeprefix("refs/tags/") for line in remote]
    formal = [parse_tag(tag) for tag in local + remote_tags if TAG.fullmatch(tag)]
    return max(formal, default=current_version)


def read_fields():
    files = {}
    for name, prefixes in FIELDS.items():
        path = ROOT / name
        with path.open(encoding="utf-8", newline="") as source:
            contents = source.read()
        matches = []
        for prefix in prefixes:
            pattern = prefix.replace(r"\n", r"\r?\n")
            found = list(re.finditer(rf"{pattern}(?P<version>{NUMBER})", contents, re.MULTILINE))
            if len(found) != 1:
                raise ValueError(f"{name}: expected one release version for {prefix}")
            matches.append(found[0])
        files[path] = contents, matches
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", type=parse_tag, metavar="TAG", help="verify the current version")
    mode.add_argument("--version", type=parse_tag, metavar="TAG", help="choose a higher release tag")
    mode.add_argument("--expect", type=parse_tag, metavar="TAG", help="require the calculated tag")
    args = parser.parse_args()

    try:
        files = read_fields()
        versions = {
            match["version"] for contents, matches in files.values() for match in matches
        }
        if args.check is not None:
            if versions != {version_text(args.check)}:
                raise ValueError("version fields do not match the release tag")
            return
        if len(versions) != 1:
            raise ValueError("version fields are inconsistent")
        current = parse_tag(f"v{versions.pop()}")
        latest = next_base(current)
        target = args.version or (latest[0], latest[1], latest[2] + 1)
        if target <= latest or target < current:
            raise ValueError("release tags must increase")
        number = version_text(target)
        if args.expect is not None and target != args.expect:
            raise ValueError(f"next release is v{number}, expected v{version_text(args.expect)}")
        for path, (contents, matches) in files.items():
            for match in reversed(matches):
                start, end = match.span("version")
                contents = contents[:start] + number + contents[end:]
            with path.open("w", encoding="utf-8", newline="") as destination:
                destination.write(contents)
        print(f"v{number}")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
