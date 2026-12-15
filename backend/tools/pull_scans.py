"""Copy scans from a deployed backend into a local scans folder, keeping their ids.

    python -m tools.pull_scans --server https://be.<site> [--token TOKEN] [--since YYYY-MM-DD]
                               [--ids ID ...] [--into data/scans] [--all] [--dry-run]

Lists the server's scans (`GET /api/scans`, which needs the server's admin token: `--token`, else
the environment's `ADMIN_TOKEN`; api/admin.py), skips those already here, and downloads the rest one
at a time as zips (`GET /api/scans/{id}/bundle`), each unpacked into `<into>/<same id>`. Only `ok`
and `incomplete` scans unless `--all`; `--ids` takes the named scans whatever their status or
date. `<into>/pulled.json` records where and when each scan came from.

The API has no creation time, so the date shown (and used by `--since`) is when the server last
wrote the scan's preview: the end of processing, or the last live frame for a scan never
processed. Scans with no preview have no date.

Downloads and half-unpacked scans wait in `.<into name>-pulling/` next to `<into>`, not inside it:
the API reads every folder in the scans folder as a scan, and one named `.x.tmp` would break
`GET /api/scans` (and startup) of a backend running on it. Each scan is renamed into place only
once it is complete.
"""

import argparse
import email.utils
import http.client
import json
import os
import re
import shutil
import sys
import uuid
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from urllib import error, request

from api import config

FINISHED = ("ok", "incomplete")
"""Statuses pulled by default. The others: `collecting`, `processing`, `failed`."""

PULLED_FILE = "pulled.json"
STATUS_FILE = "status.json"
CHUNK = 1 << 20
LIST_TIMEOUT = 60
BUNDLE_TIMEOUT = 600
"""Seconds without a byte before giving up. Long: the server builds the whole zip before it sends
the first byte."""


class PullError(Exception):
    """Something the person running the tool should read; no traceback."""


class NotFound(PullError):
    """The server answered 404."""


class UnsafeBundle(PullError):
    """The zip would write outside its folder, or is not a scan. Not retried."""


@dataclass
class RemoteScan:
    id: str
    status: str
    num_frames: int = 0
    date: datetime | None = None


# ---------- the server ----------


class Server:
    def __init__(self, url: str, token: str | None = None):
        self.url = url.rstrip("/")
        self.token = token

    def _open(self, path: str, timeout: float, headers: dict | None = None):
        url = self.url + path
        # The token goes with every request: only the list needs it, the others ignore it.
        auth = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        req = request.Request(url, headers={"User-Agent": "lantern-pull-scans", **auth, **(headers or {})})
        try:
            return request.urlopen(req, timeout=timeout)
        except error.HTTPError as answer:
            detail = _error_message(answer)
            answer.close()
            if answer.code == 404:
                raise NotFound(f"{url}: 404 {detail}".rstrip())
            raise PullError(f"{url}: HTTP {answer.code} {detail}".rstrip())
        except error.URLError as problem:
            raise PullError(f"cannot reach {self.url}: {problem.reason}")
        except (OSError, http.client.HTTPException) as problem:
            raise PullError(f"cannot reach {self.url}: {problem}")

    def list_scans(self) -> list[RemoteScan]:
        try:
            with self._open("/api/scans", LIST_TIMEOUT) as answer:
                body = answer.read()
        except NotFound:
            # The server answers a missing or wrong token as if the route did not exist.
            hint = "Check the token (--token or ADMIN_TOKEN): it must be the server's ADMIN_TOKEN." if self.token else                 "Pass the server's admin token with --token or in ADMIN_TOKEN."
            raise PullError(f"{self.url} has no /api/scans for this request. {hint} "
                            "And pass the backend's URL (https://be.<site>), not the site's.")
        try:
            items = json.loads(body)
            scans = [RemoteScan(item["id"], item["status"], item.get("num_frames", 0)) for item in items]
        except (ValueError, TypeError, KeyError):
            raise PullError(
                f"{self.url}/api/scans did not answer with a list of scans (starts with {body[:60]!r}). "
                "Pass the backend's URL (https://be.<site>), not the site's."
            )
        for scan in scans:
            if not isinstance(scan.id, str) or not config.ID_PATTERN.fullmatch(scan.id):
                raise PullError(f"the server listed a scan id that is not a valid id: {scan.id!r}")
        return scans

    def scan_date(self, scan_id: str) -> datetime | None:
        """Last-Modified of the scan's preview file. Asks for one byte and closes the connection
        after the headers either way, so it costs no download."""
        try:
            answer = self._open(f"/api/scans/{scan_id}/preview", LIST_TIMEOUT, {"Range": "bytes=0-0"})
        except PullError:
            return None
        with answer:
            stamp = answer.headers.get("Last-Modified")
        if not stamp:
            return None
        try:
            return email.utils.parsedate_to_datetime(stamp).astimezone(timezone.utc)
        except (TypeError, ValueError):
            return None

    def download_bundle(self, scan_id: str, dest: Path, progress=None) -> int:
        """Stream the scan's zip to `dest`; return its size. Raises PullError if it was cut short."""
        with self._open(f"/api/scans/{scan_id}/bundle", BUNDLE_TIMEOUT) as answer, dest.open("wb") as out:
            expected = answer.headers.get("Content-Length")
            received = 0
            try:
                while chunk := answer.read(CHUNK):
                    out.write(chunk)
                    received += len(chunk)
                    if progress:
                        progress(received, int(expected) if expected else None)
            except (OSError, http.client.HTTPException) as problem:
                raise PullError(f"download of {scan_id} broke off after {_size(received)}: {problem}")
        if expected is not None and received != int(expected):
            raise PullError(f"download of {scan_id} broke off: {received} of {expected} bytes")
        return received


def _error_message(answer: error.HTTPError) -> str:
    """The API's `{"detail": {"message": ...}}`, or the start of whatever else came back."""
    try:
        body = answer.read(4096)
    except OSError:
        return ""
    try:
        detail = json.loads(body)["detail"]
        return detail["message"] if isinstance(detail, dict) else str(detail)
    except (ValueError, TypeError, KeyError):
        return body[:120].decode("utf-8", "replace").strip()


# ---------- the local folder ----------


def staging_dir(into: Path) -> Path:
    """Next to the scans folder, so a rename moves a finished scan in, and the API never sees it."""
    return into.parent / f".{into.name}-pulling"


def local_status(into: Path, scan_id: str) -> str | None:
    """The status of the local copy, or None if there is no complete one (no readable status file)."""
    try:
        return json.loads((into / scan_id / STATUS_FILE).read_text())["status"]
    except (OSError, ValueError, TypeError, KeyError):
        return None


def extract_bundle(zip_path: Path, target: Path) -> None:
    """Unpack the zip into `target` (a scan folder), all or nothing.

    Same zip-slip rule as `store.unpack_scan_bundle`: no member with `..`, none starting with `/`
    or `\\`, and none that resolves outside the folder; checked for every member before anything is
    written. Unpacks into the staging folder and renames the result into place. A `target` that
    exists (an incomplete copy) is replaced.
    """
    staging = staging_dir(target.parent)
    staging.mkdir(parents=True, exist_ok=True)
    tmp = staging / f"{target.name}.{uuid.uuid4().hex}"
    tmp.mkdir()
    try:
        try:
            archive = zipfile.ZipFile(zip_path)
        except zipfile.BadZipFile:
            raise PullError(f"the server's bundle for {target.name} is not a valid zip")
        with archive:
            root = tmp.resolve()
            members = archive.infolist()
            for member in members:
                name = member.filename
                if ".." in name or name.startswith("/") or name.startswith("\\"):
                    raise UnsafeBundle(f"refusing the bundle for {target.name}: unsafe path {name!r}")
                if not (tmp / name).resolve().is_relative_to(root):
                    raise UnsafeBundle(f"refusing the bundle for {target.name}: {name!r} leaves the scan folder")
            try:
                for member in members:
                    out = tmp / member.filename
                    if member.is_dir():
                        out.mkdir(parents=True, exist_ok=True)
                        continue
                    out.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as source, out.open("wb") as dest:
                        shutil.copyfileobj(source, dest, CHUNK)
            except (zipfile.BadZipFile, EOFError, zipfile.LargeZipFile) as problem:
                raise PullError(f"the server's bundle for {target.name} is damaged: {problem}")
        if not (tmp / STATUS_FILE).is_file():
            raise UnsafeBundle(f"the bundle for {target.name} has no {STATUS_FILE}, so it is not a scan")
        _move_into_place(tmp, target)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _move_into_place(tmp: Path, target: Path) -> None:
    old = None
    if target.exists():
        old = staging_dir(target.parent) / f"{target.name}.old.{uuid.uuid4().hex}"
        os.rename(target, old)
    try:
        os.rename(tmp, target)
    except OSError as problem:
        if old is not None:
            os.rename(old, target)
        raise PullError(f"cannot move {target.name} into {target.parent}: {problem}")
    if old is not None:
        shutil.rmtree(old, ignore_errors=True)


def load_pulled(into: Path) -> dict:
    file = into / PULLED_FILE
    if not file.exists():
        return {}
    try:
        pulled = json.loads(file.read_text())
    except ValueError as problem:
        raise PullError(f"{file} is not valid JSON ({problem}). Fix or delete it.")
    if not isinstance(pulled, dict):
        raise PullError(f"{file} is not a JSON object. Fix or delete it.")
    return pulled


def save_pulled(into: Path, pulled: dict) -> None:
    file = into / PULLED_FILE
    tmp = file.with_name(f".{file.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(pulled, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, file)


def dir_size(path: Path) -> int:
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


# ---------- one run ----------


def pull_one(server: Server, scan: RemoteScan, into: Path, progress=None) -> int:
    """Download and unpack one scan; a failed attempt is retried once, except a 404 or an unsafe
    bundle. Returns the size of the zip."""
    staging = staging_dir(into)
    staging.mkdir(parents=True, exist_ok=True)
    zip_path = staging / f"{scan.id}.{uuid.uuid4().hex}.zip"
    try:
        for attempt in (1, 2):
            try:
                size = server.download_bundle(scan.id, zip_path, progress)
                extract_bundle(zip_path, into / scan.id)
                return size
            except (NotFound, UnsafeBundle):
                raise
            except (PullError, OSError) as failure:
                problem = failure if isinstance(failure, PullError) else PullError(f"{scan.id}: {failure}")
                if attempt == 2:
                    raise problem
                print(f"\r{_clear()}  {scan.id}: {problem}; trying once more", file=sys.stderr)
    finally:
        zip_path.unlink(missing_ok=True)
    raise AssertionError("unreachable")


def select(scans: list[RemoteScan], ids: list[str] | None, include_all: bool) -> tuple[list[RemoteScan], list[str]]:
    """The scans to consider before the date filter, and the requested ids the server lacks."""
    if ids:
        by_id = {scan.id: scan for scan in scans}
        return [by_id[i] for i in ids if i in by_id], [i for i in ids if i not in by_id]
    return [scan for scan in scans if include_all or scan.status in FINISHED], []


def since_filter(scans: list[RemoteScan], since: date | None) -> list[RemoteScan]:
    """Scans whose date (in local time) is on or after `since`. Scans without a date are left out."""
    if since is None:
        return scans
    return [scan for scan in scans if scan.date is not None and scan.date.astimezone().date() >= since]


def run(server_url: str, into: Path, since: date | None = None, ids: list[str] | None = None,
        include_all: bool = False, dry_run: bool = False, out=None, token: str | None = None) -> int:
    """Returns the exit code: 0 if every scan is here, 1 if one failed."""
    out = out or sys.stdout
    for scan_id in ids or []:
        if not config.ID_PATTERN.fullmatch(scan_id):
            raise PullError(f"{scan_id!r} is not a scan id")
    into.mkdir(parents=True, exist_ok=True)
    pulled = load_pulled(into)
    server = Server(server_url, token)

    listed = server.list_scans()
    chosen, missing = select(listed, ids, include_all)
    for scan in chosen:
        scan.date = server.scan_date(scan.id)
    chosen = sorted(since_filter(chosen, None if ids else since),
                    key=lambda s: (s.date is None, s.date or datetime.min.replace(tzinfo=timezone.utc), s.id))

    which = "named" if ids else ("all statuses" if include_all else "ok or incomplete")
    when = f", since {since}" if since and not ids else ""
    print(f"{server.url}: {len(listed)} scans, {len(chosen)} match ({which}{when}). Into {into}", file=out)
    print(f"{'id':<32}  {'status':<10}  {'date':<16}  {'size':>8}  result", file=out)

    counts = {"pulled": 0, "skipped": 0, "failed": 0}
    for scan in chosen:
        local = local_status(into, scan.id)
        if local is not None:
            note = "skipped (here)" if local == scan.status else f"skipped (here, local status {local})"
            _row(out, scan, _size(dir_size(into / scan.id)), note)
            counts["skipped"] += 1
            continue
        if dry_run:
            _row(out, scan, "-", "would pull")
            continue
        progress = _progress(scan.id) if sys.stderr.isatty() else None
        try:
            size = pull_one(server, scan, into, progress)
        except PullError as problem:
            _clear_progress(progress)
            _row(out, scan, "-", f"failed: {problem}")
            counts["failed"] += 1
            continue
        _clear_progress(progress)
        pulled[scan.id] = {
            "server": server.url,
            "pulled_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": scan.status,
            "bytes": size,
        }
        save_pulled(into, pulled)
        _row(out, scan, _size(size), "pulled")
        counts["pulled"] += 1
    for scan_id in missing:
        print(f"{scan_id:<32}  {'-':<10}  {'-':<16}  {'-':>8}  failed: not on the server", file=out)
        counts["failed"] += 1

    staging = staging_dir(into)
    if staging.is_dir() and not any(staging.iterdir()):
        staging.rmdir()
    if dry_run:
        print(f"Dry run: {sum(1 for s in chosen if local_status(into, s.id) is None)} to pull, {counts['skipped']} here.", file=out)
    else:
        print(f"{counts['pulled']} pulled, {counts['skipped']} skipped, {counts['failed']} failed.", file=out)
    return 1 if counts["failed"] else 0


def _row(out, scan: RemoteScan, size: str, result: str) -> None:
    when = scan.date.astimezone().strftime("%Y-%m-%d %H:%M") if scan.date else "-"
    print(f"{scan.id:<32}  {scan.status:<10}  {when:<16}  {size:>8}  {result}", file=out, flush=True)


def _size(num_bytes: int) -> str:
    return f"{num_bytes / 1e6:.0f} MB" if num_bytes >= 1e6 else f"{num_bytes / 1e3:.0f} kB"


def _clear() -> str:
    return "\033[K" if sys.stderr.isatty() else ""


def _progress(scan_id: str):
    def show(received: int, total: int | None) -> None:
        of = f" of {_size(total)}" if total else ""
        print(f"\r{_clear()}  {scan_id}: {_size(received)}{of}", end="", file=sys.stderr, flush=True)
    return show


def _clear_progress(progress) -> None:
    if progress:
        print(f"\r{_clear()}", end="", file=sys.stderr, flush=True)


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date like 2026-12-01")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.pull_scans",
        description="Copy scans from a deployed backend into a local scans folder, keeping their ids.",
    )
    parser.add_argument("--server", required=True, help="the backend's URL, e.g. https://be.<site>")
    parser.add_argument("--token", help="the server's ADMIN_TOKEN (default: the environment's ADMIN_TOKEN)")
    parser.add_argument("--since", type=_day, metavar="YYYY-MM-DD", help="only scans dated on or after this day (local time)")
    parser.add_argument("--ids", nargs="+", metavar="ID", help="only these scans, whatever their status or date")
    parser.add_argument("--into", type=Path, default=None, help="local scans folder (default: SCANS_DIR, else data/scans)")
    parser.add_argument("--all", dest="include_all", action="store_true", help="also collecting, processing and failed scans")
    parser.add_argument("--dry-run", action="store_true", help="show what would be pulled, download nothing")
    args = parser.parse_args(argv)
    if not re.match(r"https?://", args.server):
        parser.error("--server must start with http:// or https://")
    try:
        token = args.token or os.getenv("ADMIN_TOKEN", "").strip() or None
        return run(args.server, args.into or config.scans_dir(), args.since, args.ids, args.include_all, args.dry_run, token=token)
    except PullError as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ninterrupted; scans already pulled are complete, the current one was not moved in", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
