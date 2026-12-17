"""Create, verify, and restore local content-addressed folder snapshots."""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile, TemporaryDirectory

SHA256 = re.compile(r"[0-9a-f]{64}")


def digest_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_digest(value):
    if not isinstance(value, str) or not SHA256.fullmatch(value):
        raise ValueError(f"Invalid digest: {value!r}")
    return value


def checked_path(value):
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ".." in path.parts or "\\" in value or ":" in value:
        raise ValueError(f"Unsupported snapshot path: {value!r}")
    return Path(*path.parts)


def file_stamp(metadata):
    return metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns


def save_object(path, objects):
    temporary = None
    try:
        # Keep the temporary file beside its final name so publishing is atomic.
        with NamedTemporaryFile(dir=objects, delete=False) as output:
            temporary = Path(output.name)
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(descriptor, "rb") as source:
                before = os.fstat(source.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise ValueError(f"Not a regular file: {path}")
                digest = hashlib.sha256()
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    output.write(block)
                    digest.update(block)
                if file_stamp(before) != file_stamp(path.stat(follow_symlinks=False)):
                    raise ValueError(f"Source changed while being read: {path}")
            output.flush()
            os.fsync(output.fileno())
        object_id = digest.hexdigest()
        destination = objects / object_id
        if not destination.exists():
            temporary.replace(destination)
        return object_id
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def publish_manifest(data, manifests):
    snapshot_id = hashlib.sha256(data).hexdigest()
    temporary = None
    try:
        with NamedTemporaryFile(dir=manifests, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(manifests / f"{snapshot_id}.json")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return snapshot_id


def create_snapshot(source, store):
    source = source.resolve(strict=True)
    store = store.resolve()
    if not source.is_dir() or store.is_relative_to(source):
        raise ValueError("Select a source directory and a store outside it.")
    objects = store / "objects"
    manifests = store / "manifests"
    objects.mkdir(parents=True, exist_ok=True)
    manifests.mkdir(exist_ok=True)
    manifest = {"version": 1, "directories": [], "files": {}}
    for path in sorted(source.rglob("*")):
        name = path.relative_to(source).as_posix()
        checked_path(name)
        if path.is_symlink():
            raise ValueError(f"Symlinks are unsupported: {name}")
        if path.is_dir():
            manifest["directories"].append(name)
        elif path.is_file():
            manifest["files"][name] = save_object(path, objects)
        else:
            raise ValueError(f"Unsupported file type: {name}")
    data = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return publish_manifest(data, manifests)


def load_manifest(store, snapshot_id):
    snapshot_id = checked_digest(snapshot_id)
    data = (store / "manifests" / f"{snapshot_id}.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != snapshot_id:
        raise ValueError("Snapshot manifest failed integrity verification.")
    manifest = json.loads(data)
    if manifest["version"] != 1:
        raise ValueError("Unsupported manifest version.")
    return manifest


def verify_snapshot(store, snapshot_id):
    manifest = load_manifest(store, snapshot_id)
    for object_id in set(manifest["files"].values()):
        if digest_file(store / "objects" / checked_digest(object_id)) != object_id:
            raise ValueError(f"Corrupt snapshot object: {object_id}")
    return len(manifest["files"])


def restore_snapshot(store, snapshot_id, destination):
    manifest = load_manifest(store, snapshot_id)
    if os.path.lexists(destination):
        raise FileExistsError(f"Restore destination already exists: {destination}")
    with TemporaryDirectory(dir=destination.parent, prefix=".restore-") as directory:
        staging = Path(directory) / "snapshot"
        staging.mkdir()
        for name in manifest["directories"]:
            (staging / checked_path(name)).mkdir(parents=True, exist_ok=True)
        for name, object_id in manifest["files"].items():
            target = staging / checked_path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(store / "objects" / checked_digest(object_id), target)
            if digest_file(target) != object_id:
                raise ValueError(f"Corrupt snapshot object for {name}: {object_id}")
        if os.path.lexists(destination):
            raise FileExistsError(f"Restore destination already exists: {destination}")
        staging.rename(destination)


def demo():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "source"
        store = root / "store"
        source.mkdir()
        (source / "notes.txt").write_text("First version\n", encoding="utf-8")
        (source / "unchanged.txt").write_text("Shared content\n", encoding="utf-8")
        first = create_snapshot(source, store)
        (source / "notes.txt").write_text("Second version\n", encoding="utf-8")
        second = create_snapshot(source, store)
        restore_snapshot(store, first, root / "first")
        restore_snapshot(store, second, root / "second")
        return {
            "snapshots": [first, second],
            "object_count": len(list((store / "objects").iterdir())),
            "restored_versions": [
                (root / label / "notes.txt").read_text(encoding="utf-8").strip()
                for label in ("first", "second")
            ],
            "verified_files": [verify_snapshot(store, snapshot) for snapshot in (first, second)],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo")
    create = commands.add_parser("create")
    create.add_argument("source", type=Path)
    create.add_argument("store", type=Path)
    verify = commands.add_parser("verify")
    verify.add_argument("store", type=Path)
    verify.add_argument("snapshot")
    restore = commands.add_parser("restore")
    restore.add_argument("store", type=Path)
    restore.add_argument("snapshot")
    restore.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "demo":
            print(json.dumps(demo(), indent=2))
        elif args.command == "create":
            print(create_snapshot(args.source, args.store))
        elif args.command == "verify":
            print(f"Verified {verify_snapshot(args.store, args.snapshot)} files.")
        else:
            restore_snapshot(args.store, args.snapshot, args.destination)
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
