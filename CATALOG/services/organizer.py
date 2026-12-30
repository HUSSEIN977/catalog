"""Copy the library into a tidy folder tree. Originals are only read, never moved, renamed or changed.

The tags inside a copy can be corrected for the player, so a copy may differ from its original there, never in its sound.

A file already in the destination is replaced only when CATALOG put it there and nobody has changed it since.
Nothing in the destination is ever deleted.
"""
from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import time
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import config
from database import Database
from services import albums
from services.artwork_manager import render_for_files
from services import tags as tag_files
from services.file_writer import ApplyReport, audio_hash, file_hash, run_batch
from services.metadata import read_track
from utils.files import replace
from utils.text import display_artist, parse_year, safe_filename

log = logging.getLogger(__name__)
FIELDS = ("album artist", "artist", "album", "year", "disc", "track", "title", "genre", "file name")
COPY, UPDATE, SAME, KEPT, LEFT_OUT, PROBLEM, OLD = "copy", "update", "same", "kept", "left_out", "problem", "old"
STATES = {COPY: "Copy", UPDATE: "Update copy", SAME: "Already there", KEPT: "Name taken", LEFT_OUT: "Left out",
          PROBLEM: "Problem", OLD: "Earlier copy"}
WRITABLE = {".m4a", ".m4b", ".mp4", ".mp3", ".flac"}
LONGEST = 240                       # Windows and many players stop at 260 characters
_FIELD = re.compile(r"\{([^{}]*)\}")
_EMPTY = "\0"


@dataclass
class Item:
    kind: str                       # song, lyrics or cover
    source: str
    target: str
    state: str
    size: int = 0
    note: str = ""
    key: str = ""                   # changes whenever the source does
    embedded: bool = False          # a cover taken from inside a song
    tags: dict = field(default_factory=dict)      # what to correct inside the copy


@dataclass
class Plan:
    destination: str
    items: list[Item] = field(default_factory=list)
    problem: str = ""

    @property
    def work(self) -> list[Item]:
        return [i for i in self.items if i.state in (COPY, UPDATE)]

    @property
    def bytes(self) -> int:
        return sum(i.size for i in self.work)


# Names ------------------------------------------------------------------------
def template_problem(template: str) -> str:
    parts = template.replace("\\", "/").split("/")
    for name in _FIELD.findall(template):
        if name.strip().lower() not in FIELDS:
            return f"{{{name}}} is not a field. Use {', '.join('{' + f + '}' for f in FIELDS)}."
    if re.search(r"[{}]", _FIELD.sub("", template)):
        return "A { or } has no partner."
    if any(not part.strip(" .") for part in parts):
        return "Folder names cannot be empty or only dots."
    if ":" in template:
        return "The pattern starts inside the destination folder, so it cannot contain a colon."
    if not any(f in ("title", "file name") for f in (n.strip().lower() for n in _FIELD.findall(parts[-1]))):
        return "The file name needs {title} or {file name}."
    return ""


def render_part(part: str, values: dict[str, str]) -> str:
    """Fill one folder or file name. An empty field takes its brackets or dash with it."""
    text = _FIELD.sub(lambda m: values.get(m[1].strip().lower()) or _EMPTY, part)
    text = re.sub(rf"\s*[(\[]\s*{_EMPTY}\s*[)\]]", "", text)
    text = re.sub(rf"^\s*{_EMPTY}[\s\-_.,]*", "", text)
    text = re.sub(rf"[\s\-_.,]*{_EMPTY}\s*$", "", text)
    return re.sub(rf"[\s\-_.,]*{_EMPTY}", "", text)


def _numbers_fit(track: dict, members: list[dict]) -> bool:
    """Whether a track number can be a place on the album rather than a place in a playlist."""
    if track["track_total"]:
        return track["track_no"] <= track["track_total"]
    disc = [t["track_no"] for t in members if (t["disc_no"] or 1) == (track["disc_no"] or 1) and t["track_no"]]
    return max(disc) <= len(members) + 3


def relative_path(track: dict, album: dict | None, members: list[dict], options: dict) -> Path:
    compilation = bool(album and album["compilation"])
    template = (options["compilation"] if compilation else options["template"]).replace("\\", "/")
    discs = any((t["disc_no"] or 1) > 1 or (t["disc_total"] or 1) > 1 for t in members)
    disc, number = str(track["disc_no"] or 1), ""
    if track["track_no"] and options["numbers"] != "never" and (
            options["numbers"] == "always" or _numbers_fit(track, members)):
        number = f"{track['track_no']:02}"
        if discs and options["discs"] == "number" and "{disc}" not in template.lower():
            number = f"{disc}-{number}"
    year = album["year"] if album else parse_year(track["date"])
    stem = Path(track["path"]).stem
    values = {
        "album artist": display_artist(album["artist"] if album else track["album_artist"] or track["artist"]) or "Unknown artist",
        "artist": display_artist(track["artist"]) or "Unknown artist",
        "album": (album["title"] if album else track["album"]) or "Unknown album",
        "year": str(year or ""), "disc": disc if discs else "", "track": number,
        "title": track["title"] or stem, "genre": track["genre"] or "", "file name": stem,
    }
    *folders, name = [render_part(part, values) for part in template.split("/")]
    folders = [safe_filename(part) for part in folders]
    if discs and options["discs"] == "folder" and "{disc}" not in template.lower():
        folders.append(f"Disc {disc}")
    return Path(*folders, safe_filename(name, safe_filename(stem), 120) + Path(track["path"]).suffix.lower())


def folder_problem(db: Database, folder: str) -> str:
    """Why this folder cannot receive the copies, or an empty string."""
    if not folder.strip():
        return "Choose a folder for the organized copies."
    if not Path(folder).is_absolute():
        return "Choose a full folder path."
    chosen = Path(folder).resolve()
    if chosen.exists() and not chosen.is_dir():
        return "That is a file, not a folder."
    for row in db.folders():
        library = Path(row["path"]).resolve()
        if chosen == library or library in chosen.parents or chosen in library.parents:
            return f"The copies need their own folder, apart from your library in {library}."
    app = Path(config.__file__).resolve().parent
    if chosen == app or app in chosen.parents or any(
            chosen == p.resolve() or p.resolve() in chosen.parents for p in (config.BACKUPS, config.LOGS, config.COVERS)):
        return "CATALOG uses that folder itself. Choose another one."
    if not Path(chosen.anchor).exists():
        return f"Drive {chosen.anchor} is not connected."
    return ""


# Preview --------------------------------------------------------------------------
def saved_options(db: Database) -> dict:
    return {name: db.setting(f"organize_{name}")
            for name in ("template", "compilation", "discs", "numbers", "covers", "lyrics", "tags")}


def corrections(track: dict, album: dict | None, numbers: bool) -> dict:
    """What a player needs in the tags: one main artist, an album artist, and no playlist positions."""
    if Path(track["path"]).suffix.lower() not in WRITABLE:
        return {}
    main = display_artist(track["artist"])
    owner = display_artist(album["artist"] if album else track["album_artist"]) or main
    owner = main if owner == "Unknown artist" else owner
    wanted = {name: value for name, value in (("artist", main), ("album_artist", owner)) if value}
    if not numbers:
        wanted |= dict.fromkeys(("track_no", "track_total", "disc_no", "disc_total"))
    return {name: value for name, value in wanted.items() if track[name] != value}


def _key(info: os.stat_result) -> str:
    return f"{info.st_size}:{info.st_mtime_ns}"


def plan(db: Database, destination: str, options: dict, cancel, progress=lambda *_: None) -> Plan:
    """Work out every copy without writing anything."""
    problem = folder_problem(db, destination) or template_problem(options["template"]) or template_problem(options["compilation"])
    if problem:
        return Plan(destination, problem=problem)
    root, numbers = Path(destination).resolve(), db.setting("track_numbers") == "1"
    result = Plan(str(root))
    ours = {r["path"].casefold(): r for r in db.all("SELECT * FROM copies")}
    known = {a["id"]: a for a in db.all("SELECT id, title, artist, year, compilation FROM albums")}
    tracks = sorted(albums.tracks(db), key=lambda t: t["id"])        # steady order, so a " (2)" stays put
    members = defaultdict(list)
    for track in tracks:
        members[track["album_id"]].append(track)
    taken: set[str] = set()
    inside: dict[Path, Counter] = defaultdict(Counter)

    def state(target: Path, key: str, info: os.stat_result | None) -> tuple[str, str]:
        try:
            there = target.stat()
        except OSError:
            return COPY, ""
        row = ours.get(str(target).casefold())
        if row and (row["size"], row["mtime_ns"]) == (there.st_size, there.st_mtime_ns):
            if row["source_key"] == key:
                return SAME, ""
            same_source = row["source_key"].split("|")[0] == key.split("|")[0]
            return UPDATE, "The tags in the copy get corrected" if same_source else "The original changed since it was copied"
        if info and (info.st_size, info.st_mtime_ns) == (there.st_size, there.st_mtime_ns):
            return SAME, ""
        return KEPT, "Another file has this name there. It is kept and nothing is copied over it."

    for done, track in enumerate(tracks, 1):
        if cancel.is_set():
            break
        if done % 50 == 0:
            progress(done, len(tracks), "Checking names")
        if track["leave_out"]:
            result.items.append(Item("song", track["path"], "", LEFT_OUT, track["size"], "Ticked as Leave out in Duplicates"))
            continue
        album = known.get(track["album_id"])
        target = root / relative_path(track, album, members[track["album_id"]] if album else [track], options)
        room = LONGEST - len(str(target.parent)) - len(target.suffix) - 5
        if room < 12:
            result.items.append(Item("song", track["path"], str(target), PROBLEM, track["size"], "The folder path is too long for Windows"))
            continue
        stem = target.stem if len(target.stem) <= room else target.stem[:room].rstrip(" .")
        target, copy, note = target.with_name(stem + target.suffix), 1, ""
        while str(target).casefold() in taken:
            copy += 1
            target = target.with_name(f"{stem} ({copy}){target.suffix}")
            note = "Another song has the same name, so this one gets a number"
        taken.add(str(target).casefold())
        try:
            info = os.stat(track["path"])
        except OSError:
            result.items.append(Item("song", track["path"], str(target), PROBLEM, track["size"], "The file is no longer there. Scan again."))
            continue
        fixes = corrections(track, album, numbers) if options.get("tags") == "1" else {}
        key = _key(info) + (f"|{json.dumps(fixes, sort_keys=True)}" if fixes else "")
        status, why = state(target, key, None if fixes else info)
        result.items.append(Item("song", track["path"], str(target), status, info.st_size, why or note, key, tags=fixes))
        inside[target.parent][track["album_id"]] += 1
        if options["lyrics"] == "1" and track["lyrics_file"]:
            words = target.with_suffix(Path(track["lyrics_file"]).suffix.lower())
            try:
                info = os.stat(track["lyrics_file"])
            except OSError:
                continue
            if str(words).casefold() not in taken:
                taken.add(str(words).casefold())
                status, why = state(words, _key(info), info)
                result.items.append(Item("lyrics", track["lyrics_file"], str(words), status, info.st_size, why, _key(info)))

    if options["covers"] == "1":
        chosen = {r["id"]: r for r in db.all(
            "SELECT a.id, w.path, w.sha256, w.bytes FROM albums a JOIN album_artwork aw ON aw.id=a.selected_id "
            "JOIN artwork w ON w.id=aw.artwork_id")}
        for folder, found in inside.items():
            if len(found) != 1 or None in found:                     # a mixed folder has no one cover
                continue
            album_id, target = next(iter(found)), folder / "cover.jpg"
            pick = chosen.get(album_id)
            if pick and Path(pick["path"]).is_file():
                item = Item("cover", pick["path"], str(target), COPY, pick["bytes"], "", pick["sha256"])
            else:
                art = Counter(t["art_hash"] for t in members[album_id] if t["art_hash"])
                if not art:
                    continue
                digest = art.most_common(1)[0][0]
                source = next(t for t in members[album_id] if t["art_hash"] == digest)
                item = Item("cover", source["path"], str(target), COPY, 200_000, "", digest, embedded=True)
            item.state, item.note = state(target, item.key, None)
            taken.add(str(target).casefold())
            result.items.append(item)

    for path, row in ours.items():
        if path not in taken and root in Path(row["path"]).parents and Path(row["path"]).exists():
            result.items.append(Item("song", "", row["path"], OLD, row["size"],
                                     "Copied earlier under this name. No longer used, and kept."))
    if result.work and not result.problem:
        place = next(p for p in (root, *root.parents) if p.exists())
        if shutil.disk_usage(place).free < result.bytes + 300_000_000:
            result.problem = "There is not enough free space in the destination."
    return result


# Copying ------------------------------------------------------------------------------
def _put(db: Database, temporary: Path, item: Item) -> None:
    """Move a finished copy into place without ever replacing somebody else's file."""
    target = Path(item.target)
    if item.state == UPDATE:
        row, there = db.one("SELECT * FROM copies WHERE path=?", (item.target,)), target.stat()
        if not row or (row["size"], row["mtime_ns"]) != (there.st_size, there.st_mtime_ns):
            raise ValueError("The copy was changed by another program, so it was kept.")
        replace(temporary, target)
    else:
        if target.exists():
            raise ValueError("Another file took this name, so it was kept.")
        os.rename(temporary, target)               # on Windows this refuses to replace a file
    now = target.stat()
    with db.write() as con:
        con.execute("INSERT OR REPLACE INTO copies VALUES (?,?,?,?,?)",
                    (item.target, item.key, now.st_size, now.st_mtime_ns, time.time()))


def _correct(copy: Path, changes: dict) -> None:
    """Write the corrected tags into a copy and make sure that nothing else in it changed."""
    sound, old = audio_hash(copy), read_track(copy)
    tag_files.write(copy, changes)
    os.utime(copy)                                 # a player looks at the date to notice new tags
    new = read_track(copy)
    if audio_hash(copy) != sound:
        raise ValueError("The audio check failed, so this copy was thrown away.")
    for name, value in vars(old).items():
        if name not in ("bitrate", "year") and getattr(new, name) != changes.get(name, value):
            raise ValueError(f"The {name.replace('_', ' ')} check failed, so this copy was thrown away.")


def _copy(db: Database, item: Item) -> None:
    target = Path(item.target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".catalog-{uuid.uuid4().hex}{target.suffix}")
    try:
        if item.kind == "cover":
            data = read_track(item.source).artwork if item.embedded else Path(item.source).read_bytes()
            if not data:
                raise ValueError("The song no longer has a cover.")
            temporary.write_bytes(render_for_files(data, None, "JPEG", 92))
        else:
            digest = hashlib.sha256()
            before = os.stat(item.source)
            source_key = item.key.split("|")[0]
            if _key(before) != source_key:
                raise ValueError("The file changed since the preview. Preview again.")
            with open(item.source, "rb") as read, open(temporary, "xb") as write:
                while chunk := read.read(1 << 20):
                    digest.update(chunk)
                    write.write(chunk)
            if file_hash(temporary) != digest.hexdigest() or _key(os.stat(item.source)) != source_key:
                raise ValueError("The copy did not match the original, so it was thrown away.")
            shutil.copystat(item.source, temporary)
            os.chmod(temporary, stat.S_IREAD | stat.S_IWRITE)
            if item.tags:
                _correct(temporary, item.tags)
        _put(db, temporary, item)
    finally:
        temporary.unlink(missing_ok=True)


def run(db: Database, plan_: Plan, cancel, progress=lambda *_: None) -> tuple[ApplyReport, Path]:
    """Carry out a preview. Returns the report and the log file."""
    problem = plan_.problem or folder_problem(db, plan_.destination)
    if problem:
        raise ValueError(problem)
    steps = [{"path": item.target, "item": item} for item in plan_.work]
    report = run_batch(steps, lambda step: _copy(db, step["item"]), cancel, progress)
    failed = dict(report.failed)
    done = report.changed + len(report.failed)
    log_file = config.LOGS / f"organize-{time.strftime('%Y%m%d-%H%M%S')}.csv"
    save_list(log_file, [Item(i.kind, i.source, i.target, i.state, i.size,
                              failed.get(i.target) or ("Done" if index < done else "Not reached"))
                         for index, i in enumerate(plan_.work)])
    return report, log_file


def save_list(path: Path | str, items: list[Item]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        out = csv.writer(handle)
        out.writerow(["Kind", "Action", "From", "To", "Bytes", "Note"])
        out.writerows([i.kind, STATES[i.state], i.source, i.target, i.size, i.note] for i in items)
