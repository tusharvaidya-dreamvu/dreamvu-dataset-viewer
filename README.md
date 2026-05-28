# DreamVu Dataset Viewer

Tools for browsing and downloading DreamVu datasets from IBM Cloud Object Storage.

## Components

| File | Description |
|---|---|
| `dreamvu_studio.py` | Web UI — Flask app to browse, preview, and stream files |
| `dreamvu_cli.py` | CLI tool — terminal-based list, download, and sync |

---

## Web Studio

Browser-based viewer with video streaming, image preview, and YUV decoding.

### Run

```bash
pip install -r requirements.txt
python dreamvu_studio.py
```

Open http://localhost:5000 and log in with your IBM COS credentials.

---

## CLI Tool (`dreamvu_cli.py`)

Command-line tool for listing and downloading data from the buckets. Useful on remote servers (no browser needed).

### Install

```bash
pip install -r requirements.txt

# Add to PATH (run once)
chmod +x dreamvu_cli.py
ln -sf $(pwd)/dreamvu_cli.py ~/.local/bin/dreamvu
```

### Setup

```bash
dreamvu configure
```

Prompts for network type, access key, and secret key. Credentials are saved to `~/.config/dreamvu/config.json` (mode 600).

**Network types:**

| Type | Endpoint | Use when |
|---|---|---|
| `public` | `s3.jp-tok.cloud-object-storage.appdomain.cloud` | Home / office |
| `private` | `s3.private.jp-tok...` | Inside IBM Cloud |
| `direct` | `s3.direct.jp-tok...` | IBM Bare Metal / VPC |

### Buckets

| Alias | Bucket | Description |
|---|---|---|
| `a` / `raw` | `bucket-ipod6qb31z9t9pa` | Raw Captures |
| `b` / `processed` | `bucket-3f32pcrtuf65h3h-processed-raw` | Processed Data |

```bash
dreamvu buckets   # show all buckets and aliases
```

### Commands

**List files:**
```bash
dreamvu ls                          # root of default bucket (Bucket A)
dreamvu ls -b b                     # Bucket B
dreamvu ls some/folder/             # specific prefix
dreamvu ls -l some/folder/          # long format (size + date)
dreamvu ls --all                    # recursive, no folder grouping
```

**Download a single file:**
```bash
dreamvu cp path/to/file.mp4 ./downloads/
dreamvu cp path/to/file.mp4 . -b b
```

**Sync a folder:**
```bash
dreamvu sync captures/session_01/ ./local_data/
dreamvu sync captures/ ./all_data/ -b b --jobs 8    # 8 parallel downloads
dreamvu sync captures/ ./all_data/ --dry-run        # preview without downloading
dreamvu sync captures/ ./all_data/ --overwrite      # re-download existing files
```

### Credentials

Credentials are stored in `~/.config/dreamvu/config.json` with `chmod 600`. Never commit this file — it is excluded by `.gitignore`.

---

## Requirements

- Python 3.10+
- See `requirements.txt` for dependencies
