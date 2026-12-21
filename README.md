# Local Backup and Recovery Engine

Take immutable snapshots of a local folder, verify stored bytes, and restore a selected version into a new directory. Snapshots share identical files by SHA-256 digest. The engine publishes a manifest only after it has stored every referenced object.

## Run the synthetic demo

```sh
docker build -t local-backup-recovery .
docker run --rm --network none local-backup-recovery
```

The demo creates two versions of a folder, verifies both, and restores them independently. The four file references use three stored objects because the unchanged file is shared.

## Local commands

```sh
python snapshot.py create SOURCE STORE
python snapshot.py verify STORE SNAPSHOT_ID
python snapshot.py restore STORE SNAPSHOT_ID NEW_DIRECTORY
```

Keep the backup store outside the source directory. The starter preserves directory structure and regular file bytes. Run a snapshot against a stable source folder for point-in-time consistency across files.

## Next development milestone

Add chunk-level deduplication and a recovery check for interrupted writers, including safe cleanup of objects left behind by incomplete snapshots.

## License

This project is available under the [MIT License](LICENSE).
