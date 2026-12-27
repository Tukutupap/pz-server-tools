"""Shared by both Pit Radio jobs: read the server logs over SFTP."""
import calendar
import io
import os
import re
import stat
import time

import paramiko

STAMP = re.compile(r"^\[(\d\d)-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)\.\d+\]")
FILE = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d_(\w+)\.txt")


def line_time(line):
    """UTC seconds of a log line, or None."""
    m = STAMP.match(line)
    if not m:
        return None
    day, month, year, hour, minute, second = map(int, m.groups())
    return calendar.timegm((2000 + year, month, day, hour, minute, second))


def fetch(wanted):
    """{log type: lines in time order}. wanted: {log type: oldest useful time}.

    Each boot moves the previous boot's files into logs_<date>/, so those folders are read too.
    """
    for attempt in range(4):
        try:
            return _fetch(wanted)
        except (paramiko.SSHException, OSError, EOFError):
            if attempt == 3:
                raise
            time.sleep(15 * (attempt + 1))  # usually a server restart


def _fetch(wanted):
    root = (os.environ.get("LOGS_DIR") or "/server-data/Logs").rstrip("/")
    transport = paramiko.Transport((os.environ["SFTP_HOST"], int(os.environ.get("SFTP_PORT") or 22)))
    try:
        transport.connect(username=os.environ["SFTP_USER"], password=os.environ["SFTP_PASSWORD"])
        sftp = paramiko.SFTPClient.from_transport(transport)
        files, folders = {}, [root]
        for folder in folders:
            for entry in sftp.listdir_attr(folder):
                m = FILE.fullmatch(entry.filename)
                if stat.S_ISDIR(entry.st_mode or 0):
                    if folder == root and entry.filename.startswith("logs_"):
                        folders.append(f"{root}/{entry.filename}")
                elif m and m.group(1) in wanted and (entry.st_mtime or 0) >= wanted[m.group(1)]:
                    # A file moved while we list is the same file: keep the latest place.
                    files[entry.filename] = (m.group(1), f"{folder}/{entry.filename}")
        lines = {kind: [] for kind in wanted}
        for name in sorted(files):
            kind, path = files[name]
            data = io.BytesIO()
            sftp.getfo(path, data)
            lines[kind] += [l for l in data.getvalue().decode("utf-8", "replace").splitlines()
                            if (line_time(l) or 0) >= wanted[kind]]
        return {kind: sorted(rows, key=line_time) for kind, rows in lines.items()}
    finally:
        transport.close()


def join_times(connections):
    """{username: time of first completed join}, oldest first."""
    first = {}
    for line in connections:
        if 'event="fully-connected"' in line:
            m = re.search(r' username="([^"]*)"', line)
            if m and m.group(1) not in ("", "null"):
                first.setdefault(m.group(1), line_time(line))
    return first
