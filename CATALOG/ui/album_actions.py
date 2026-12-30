"""What you can do with an album or songs from any screen: play, merge, file under a language, move to the Recycle Bin."""
from __future__ import annotations

from collections import Counter

from PySide6.QtWidgets import QMenu, QMessageBox

from services import albums, file_writer, language, remove, shelf
from services.spotify_import import MOODS
from utils.text import display_artist, format_size, plural, split_artists


def play_album(context, album: dict, mixed: bool = False) -> None:
    context.player.play(albums.album_tracks(context.db, album["id"]), mixed=mixed)


def fill_menu(menu: QMenu, context, parent, album: dict) -> None:
    songs = lambda: albums.album_tracks(context.db, album["id"])
    menu.addAction("Play", lambda: play_album(context, album))
    menu.addAction("Play after the current songs", lambda: context.player.add(songs()))
    menu.addSeparator()
    menu.addAction("Edit tags", lambda: context.edit_tracks.emit([t["id"] for t in songs()]))
    menu.addAction("Lyrics", lambda: context.show_lyrics.emit(songs()[0]["id"])).setEnabled(album["track_count"] > 0)
    menu.addAction("Change cover", lambda: context.show_artwork.emit(album["id"]))
    menu.addAction("Merge with another album", lambda: merge(context, parent, album))
    now = context.db.value("SELECT mood FROM album_moods WHERE album_id=?", (album["id"],))
    moods = menu.addMenu("Mood")
    for name, value in (*((m, m) for m in MOODS), (shelf.UNKNOWN["moods"], "")):
        item = moods.addAction(name, lambda v=value: set_mood(context, album["id"], v))
        item.setCheckable(True)
        item.setChecked(value == now)
    moods.addSeparator()
    moods.addAction("Use the mood from my list", lambda: set_mood(context, album["id"], None)).setEnabled(now is not None)
    menu.addSeparator()
    leads = Counter(split_artists(t["artist"])[0] for t in songs() if split_artists(t["artist"]))
    if leads:
        artist = leads.most_common(1)[0][0]
        for where, name in shelf.LANGUAGES.items():
            menu.addAction(f"File {artist} under {name}", lambda w=where: _file(context, artist, w))
        menu.addSeparator()
    menu.addAction("Delete album", lambda: to_bin(context, parent, songs(), album["title"]))


def _file(context, artist: str, where: str) -> None:
    language.decide(context.db, artist, where)
    context.message.emit(f"{artist} is now filed under " + shelf.LANGUAGES[where])
    context.library_changed.emit()


def set_mood(context, album_id: int, mood: str | None) -> None:
    shelf.set_mood(context.db, album_id, mood)
    context.message.emit("The mood comes from your list again" if mood is None else f"Mood: {mood or 'none'}")
    context.recounted.emit()


MANY = 50                 # more songs than this are never deleted without a question


def _must_ask(context, tracks: list[dict], album: str, key: bool = False) -> bool:
    if key and context.db.setting("delete_key") == "now":
        return len(tracks) > MANY
    choice = context.db.setting("ask_delete")
    if choice not in ("albums", "never") or len(tracks) > MANY:
        return True
    if choice == "never":
        return False
    if album:
        return True
    picked = Counter(t["album_id"] for t in tracks if t["album_id"])
    return any(n > 1 and n == context.db.value("SELECT COUNT(*) FROM tracks WHERE album_id=? AND missing=0", (a,))
               for a, n in picked.items())


def merge(context, parent, album: dict, others: list[dict] | None = None) -> None:
    from ui.merge_dialog import MergeDialog
    MergeDialog(parent.window(), context, album, others).open()


def merge_chosen(context, parent, chosen: list[dict]) -> None:
    """Bring these albums together on the one with the most songs."""
    main = max(chosen, key=lambda a: a["track_count"])
    merge(context, parent, main, [a for a in chosen if a["id"] != main["id"]])


def delete_albums(context, parent, chosen: list[dict], key: bool = False) -> None:
    songs = [t for a in chosen for t in albums.album_tracks(context.db, a["id"])]
    to_bin(context, parent, songs, chosen[0]["title"] if len(chosen) == 1 else plural(len(chosen), "album"), key)


def to_bin(context, parent, tracks: list[dict], album: str = "", key: bool = False) -> None:
    """Ask if the settings say so, then move songs to the Recycle Bin. `key`: the Delete key was pressed."""
    tracks = [t for t in tracks if not t["missing"] and t["id"] not in context.leaving]
    if not tracks:
        return
    if not _must_ask(context, tracks, album, key):
        start_removing(context, parent, tracks)
        return
    what = f"{album}, {plural(len(tracks), 'song')}," if album else \
        (tracks[0]["title"] or "this song") if len(tracks) == 1 else plural(len(tracks), "song")
    names = [f"{t['title'] or 'No title'}, {display_artist(t['artist'])}" for t in tracks[:12]]
    if len(tracks) > 12:
        names.append(f"and {len(tracks) - 12:,} more")
    box = QMessageBox(QMessageBox.Icon.Warning, "Move to the Recycle Bin", f"Move {what} to the Recycle Bin?", parent=parent.window())
    box.setInformativeText("\n".join(names) + f"\n\n{format_size(sum(t['size'] for t in tracks))}. Lyrics files saved beside the "
                           "songs go with them. You can put everything back in Settings until you empty the Recycle Bin.")
    yes = box.addButton("Move to the Recycle Bin", QMessageBox.ButtonRole.DestructiveRole)
    no = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(no)
    box.setEscapeButton(no)
    box.exec()
    if box.clickedButton() is yes:
        start_removing(context, parent, tracks)


def undo_delete(context) -> None:
    """Put back what was deleted last."""
    if not context.removed:
        context.message.emit("Nothing was deleted since CATALOG opened. Settings can put back older songs.")
        return
    batch = context.removed.pop()

    def done(report):
        context.library_changed.emit()
        context.message.emit(f"Put back {plural(report.changed, 'file')}" + (
            f". {len(report.failed):,} could not be put back: {report.failed[0][1]}" if report.failed else ""))

    context.tasks.start(lambda t: remove.put_back(context.db, batch, t.cancelled), done,
                        lambda error: context.message.emit(str(error)), critical=True)


def start_removing(context, parent, tracks: list[dict], after=None, progress=None):
    window, batch, ids = parent.window(), file_writer.new_batch(), {t["id"] for t in tracks}
    context.files_changing()
    context.leaving |= ids

    def done(report):
        context.leaving -= ids
        if report.changed:
            context.removed.append(batch)
        context.library_changed.emit()
        if report.failed:
            from ui.artwork_preview import show_report
            show_report(window, report, "moved", "Moved to the Recycle Bin:", "Recycle Bin")
        else:
            context.message.emit(f"Moved {plural(report.changed, 'song')} to the Recycle Bin. Ctrl+Z puts {'it' if report.changed == 1 else 'them'} back.")
        if after:
            after(report)

    def failed(error):
        context.leaving -= ids
        context.library_changed.emit()
        QMessageBox.warning(window, "Recycle Bin", str(error))

    return context.tasks.start(lambda t: remove.remove(context.db, tracks, t.cancelled, (lambda *s: t.post(progress, *s)) if progress else
                                                       (lambda *_: None), batch), done, failed, critical=True)
