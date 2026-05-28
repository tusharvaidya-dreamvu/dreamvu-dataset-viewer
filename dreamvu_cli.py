#!/usr/bin/env python3
"""
DreamVu CLI — copy/sync data from IBM Cloud Object Storage buckets.

Usage:
  dreamvu configure                     # save credentials
  dreamvu ls [PREFIX]                   # list objects
  dreamvu cp <KEY> <LOCAL_PATH>         # download a single file
  dreamvu sync <PREFIX> <LOCAL_DIR>     # sync a prefix to local dir
  dreamvu buckets                       # list available buckets
"""

import boto3
import click
import json
import os
import sys
from botocore.client import Config
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

# ── Config ────────────────────────────────────────────────────────────────────

CONFIG_PATH = Path.home() / ".config" / "dreamvu" / "config.json"

ENDPOINTS = {
    "public":  "https://s3.jp-tok.cloud-object-storage.appdomain.cloud",
    "private": "https://s3.private.jp-tok.cloud-object-storage.appdomain.cloud",
    "direct":  "https://s3.direct.jp-tok.cloud-object-storage.appdomain.cloud",
}

BUCKETS = {
    "bucket-ipod6qb31z9t9pa":              "Bucket A (Raw Captures)",
    "bucket-3f32pcrtuf65h3h-processed-raw": "Bucket B (Processed)",
}

# Short aliases → full bucket ID
BUCKET_ALIASES = {
    "a":   "bucket-ipod6qb31z9t9pa",
    "raw": "bucket-ipod6qb31z9t9pa",
    "b":   "bucket-3f32pcrtuf65h3h-processed-raw",
    "processed": "bucket-3f32pcrtuf65h3h-processed-raw",
}

DEFAULT_BUCKET = "a"   # resolved via resolve_bucket() at command time


def resolve_bucket(name: str) -> str:
    """Resolve alias/short-name/full-id → canonical bucket ID."""
    if name in BUCKETS:
        return name
    if name in BUCKET_ALIASES:
        return BUCKET_ALIASES[name]
    # Check config default
    cfg = load_config()
    if name == "default":
        return cfg.get("default_bucket", BUCKET_ALIASES["a"])
    click.secho(
        f"Unknown bucket '{name}'. Use: a, b, raw, processed, or full bucket ID.\n"
        f"Run 'dreamvu buckets' to see options.",
        fg="red", err=True,
    )
    sys.exit(1)


def load_config() -> dict:
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text())
    return {}


def save_config(cfg: dict):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2))
    CONFIG_PATH.chmod(0o600)


def get_client(cfg: dict):
    endpoint = ENDPOINTS.get(cfg.get("network", "public"), ENDPOINTS["public"])
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=cfg["access_key"],
        aws_secret_access_key=cfg["secret_key"],
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def require_config(ctx, _param, _value):
    cfg = load_config()
    if not cfg.get("access_key") or not cfg.get("secret_key"):
        click.echo("No credentials found. Run:  dreamvu configure", err=True)
        sys.exit(1)
    return cfg


# ── CLI ───────────────────────────────────────────────────────────────────────

@click.group()
@click.version_option("1.0.0")
def cli():
    """DreamVu bucket CLI — browse and download IBM COS data."""


@cli.command()
def configure():
    """Save IBM COS credentials to ~/.config/dreamvu/config.json"""
    cfg = load_config()

    click.echo("Network type:")
    for k in ENDPOINTS:
        click.echo(f"  {k}")
    network = click.prompt("Choose network", default=cfg.get("network", "public"))

    access_key = click.prompt("Access Key ID", default=cfg.get("access_key", ""), hide_input=False)
    secret_key = click.prompt("Secret Access Key", default="", hide_input=True)

    click.echo("\nDefault bucket (used when -b is not specified):")
    click.echo("  a / raw        → Bucket A (Raw Captures)")
    click.echo("  b / processed  → Bucket B (Processed)")
    default_bucket = resolve_bucket(click.prompt("Default bucket", default="a"))

    cfg.update({"network": network, "access_key": access_key, "secret_key": secret_key, "default_bucket": default_bucket})

    # Verify credentials
    click.echo("Verifying credentials...")
    try:
        get_client(cfg).list_buckets()
        save_config(cfg)
        click.secho("✓ Credentials saved and verified.", fg="green")
    except Exception as e:
        click.secho(f"✗ Connection failed: {e}", fg="red")
        sys.exit(1)


@cli.command()
def buckets():
    """List available buckets and their aliases."""
    cfg = load_config()
    default = cfg.get("default_bucket", BUCKET_ALIASES["a"])
    click.echo("\n  Alias      Bucket ID                                  Label")
    click.echo("  " + "-" * 75)
    for alias, bucket_id in [("a / raw", "bucket-ipod6qb31z9t9pa"),
                               ("b / processed", "bucket-3f32pcrtuf65h3h-processed-raw")]:
        marker = " ◀ default" if bucket_id == default else ""
        click.echo(f"  {alias:<14} {bucket_id:<42} {BUCKETS[bucket_id]}{marker}")
    click.echo()
    click.echo("  Use -b a  or  -b b  in ls/cp/sync commands.")
    click.echo("  Run 'dreamvu configure' to change the default bucket.\n")


@cli.command("ls")
@click.argument("prefix", default="")
@click.option("-b", "--bucket", default=DEFAULT_BUCKET, help="Bucket: a, b, raw, processed, or full ID", show_default=True)
@click.option("-l", "--long", is_flag=True, help="Show size and date")
@click.option("--all", "show_all", is_flag=True, help="List all keys recursively (no delimiter)")
@click.pass_context
def ls(ctx, prefix, bucket, long, show_all):
    """List objects at PREFIX in the bucket.\n
    \b
    Bucket aliases:  a / raw        → Bucket A (Raw Captures)
                     b / processed  → Bucket B (Processed)
    """
    cfg = load_config()
    if not cfg.get("access_key"):
        click.echo("Run: dreamvu configure", err=True); sys.exit(1)
    bucket = resolve_bucket(bucket)
    s3 = get_client(cfg)

    label = BUCKETS.get(bucket, bucket)
    click.secho(f"  bucket: {label}  [{bucket}]", fg="cyan")
    click.echo(f"  path:   /{prefix or ''}\n")

    search_prefix = prefix
    if search_prefix and not search_prefix.endswith("/"):
        search_prefix += "/"

    paginator = s3.get_paginator("list_objects_v2")
    kwargs = dict(Bucket=bucket, Prefix=search_prefix)
    if not show_all:
        kwargs["Delimiter"] = "/"

    try:
        total_files = 0
        for page in paginator.paginate(**kwargs):
            for folder in page.get("CommonPrefixes", []):
                click.echo(click.style(f"  📁 {folder['Prefix']}", fg="yellow"))
            for obj in page.get("Contents", []):
                total_files += 1
                if long:
                    size = obj["Size"]
                    date = obj["LastModified"].strftime("%Y-%m-%d %H:%M")
                    size_str = f"{size/1024/1024:.2f} MB" if size > 1024 else f"{size} B"
                    click.echo(f"  {date}  {size_str:>10}  {obj['Key']}")
                else:
                    click.echo(f"  {obj['Key']}")
        if total_files == 0 and not show_all:
            click.echo("  (empty or only folders — use --all to recurse)")
    except Exception as e:
        click.secho(f"Error: {e}", fg="red"); sys.exit(1)


@cli.command("cp")
@click.argument("key")
@click.argument("local_path", default=".")
@click.option("-b", "--bucket", default=DEFAULT_BUCKET, help="Bucket: a, b, raw, processed, or full ID", show_default=True)
def cp(key, local_path, bucket):
    """Download a single file KEY to LOCAL_PATH."""
    cfg = load_config()
    if not cfg.get("access_key"):
        click.echo("Run: dreamvu configure", err=True); sys.exit(1)
    bucket = resolve_bucket(bucket)
    s3 = get_client(cfg)

    dest = Path(local_path)
    if dest.is_dir():
        dest = dest / Path(key).name

    dest.parent.mkdir(parents=True, exist_ok=True)

    try:
        meta = s3.head_object(Bucket=bucket, Key=key)
        total = meta["ContentLength"]

        with click.progressbar(length=total, label=Path(key).name, width=50) as bar:
            downloaded = [0]

            def progress(chunk):
                downloaded[0] += chunk
                bar.update(chunk)

            s3.download_file(bucket, key, str(dest), Callback=progress)

        click.secho(f"✓ Saved to {dest}", fg="green")
    except Exception as e:
        click.secho(f"Error: {e}", fg="red"); sys.exit(1)


@cli.command("sync")
@click.argument("prefix")
@click.argument("local_dir", default=".")
@click.option("-b", "--bucket", default=DEFAULT_BUCKET, help="Bucket: a, b, raw, processed, or full ID", show_default=True)
@click.option("-j", "--jobs", default=4, show_default=True, help="Parallel downloads")
@click.option("--dry-run", is_flag=True, help="Show what would be downloaded without downloading")
@click.option("--overwrite", is_flag=True, help="Re-download files that already exist")
def sync(prefix, local_dir, bucket, jobs, dry_run, overwrite):
    """Sync all objects under PREFIX to LOCAL_DIR."""
    cfg = load_config()
    if not cfg.get("access_key"):
        click.echo("Run: dreamvu configure", err=True); sys.exit(1)
    bucket = resolve_bucket(bucket)
    s3 = get_client(cfg)

    local_root = Path(local_dir)
    paginator = s3.get_paginator("list_objects_v2")

    # Collect all keys
    click.echo(f"Scanning {bucket}/{prefix} ...")
    objects = []
    try:
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                objects.append(obj)
    except Exception as e:
        click.secho(f"Error listing objects: {e}", fg="red"); sys.exit(1)

    if not objects:
        click.echo("No objects found."); return

    # Filter already-downloaded
    to_download = []
    skipped = 0
    for obj in objects:
        rel = obj["Key"][len(prefix):].lstrip("/")
        dest = local_root / rel
        if not overwrite and dest.exists() and dest.stat().st_size == obj["Size"]:
            skipped += 1
            continue
        to_download.append((obj["Key"], dest, obj["Size"]))

    total_size = sum(s for _, _, s in to_download)
    click.echo(f"  {len(objects)} objects found  |  {skipped} skipped (already exist)  |  {len(to_download)} to download  ({total_size/1024/1024:.1f} MB)")

    if dry_run:
        for key, dest, size in to_download:
            click.echo(f"  would download: {key}  →  {dest}  ({size/1024:.0f} KB)")
        return

    if not to_download:
        click.secho("Nothing to do.", fg="green"); return

    # Parallel download
    errors = []

    def download_one(args):
        key, dest, _ = args
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            s3.download_file(bucket, key, str(dest))
            return key, None
        except Exception as e:
            return key, str(e)

    with click.progressbar(length=len(to_download), label="Downloading", width=50) as bar:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = {pool.submit(download_one, args): args for args in to_download}
            for future in as_completed(futures):
                key, err = future.result()
                bar.update(1)
                if err:
                    errors.append((key, err))

    if errors:
        click.secho(f"\n✗ {len(errors)} errors:", fg="red")
        for key, err in errors:
            click.echo(f"  {key}: {err}")
    else:
        click.secho(f"\n✓ {len(to_download)} files synced to {local_root}", fg="green")


if __name__ == "__main__":
    cli()
