"""Which music is English, Arabic or in another language.

Arabic is found whether its tags use Arabic letters or English ones ("Ya Mesaharny", "Wo3ood"). English and the other
languages are told apart by the lyrics, and without lyrics by the title and by the artist's other songs.
"""
from __future__ import annotations

import os
import re
from collections import Counter, defaultdict

from rapidfuzz import fuzz, process

from database import Database
from services import lyrics
from utils.text import normalize, split_artists

ARABIC, ENGLISH, FOREIGN = "arabic", "english", "foreign"
_LETTERS = re.compile("[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]")
_GENRES = re.compile(r"\b(arab\w*|egyptian|khaleeji|khaliji|mahraganat|shaabi|dabke|tarab|ra[iï]|chaabi|gnawa|lebanese|iraqi|"
                     r"moroccan|algerian|tunisian|syrian|palestinian|sudanese|saudi|kuwaiti|levantine|belly dance|nasheed|quran)\b", re.I)

# Well-known names. Spelling differs a lot between files, so they are compared by sound as well.
ARTISTS = """
Umm Kulthum; Oum Kalsoum; Om Kolthoum; Om Kalthoum; Oum Kalthoum; Umm Kalthoum; Fairuz; Fairouz; Fayrouz; Abdel Halim Hafez;
Mohammed Abdel Wahab; Farid El Atrache; Farid Al Atrash; Asmahan; Warda; Warda Al Jazairia; Sabah; Wadih El Safi; Sabah Fakhri;
Baligh Hamdi; Najat Al Saghira; Nagat; Shadia; Layla Murad; Leila Mourad; Sayed Darwish; Ahmed Adaweya; Abd El Basset Hamouda;
Hakim; Amr Diab; Tamer Hosny; Tamer Ashour; Mohamed Mounir; Mohamed Hamaki; Mohamed Fouad; Hamid Al Shaeri; Hamid El Shaeri;
Hany Shaker; Medhat Saleh; Angham; Sherine; Sherine Abdel Wahab; Ruby; Carmen Soliman; Ehab Tawfik; Moustafa Amar; Hisham Abbas;
Ramy Sabry; Ramy Gamal; Ramy Ayach; Ramy Essam; Hamza Namira; Cairokee; Amir Eid; Massar Egbari; Wust El Balad; Black Theama;
Sharmoofers; Disco Misr; Marwan Pablo; Marwan Moussa; Wegz; Abyusif; Afroto; Shahyn; Ahmed Mekky; Zap Tharwat; Lege-Cy; Batistuta;
Mohamed Ramadan; Hassan Shakosh; Omar Kamal; Hamo Bika; Oka Wi Ortega; Sadat; Islam Chipsy; Molotof; El Waili; Dina El Wedidi;
Maryam Saleh; Tamer Abu Ghazaleh; Kairo Is Koming; TUL8TE; Hana Yousry; Karim Osama; Abo El Anwar; 3ab3az; Ziad Zaza; Al Nather;
Shabjdeed; Daboor; Shabmouri; BLTNM; Tamer Nafar; Mashrou' Leila; Rami Ayach; Nancy Ajram; Elissa; Haifa Wehbe; Najwa Karam;
Wael Kfoury; Wael Jassar; Ragheb Alama; George Wassouf; Georges Wassouf; Melhem Zein; Assi El Hallani; Marcel Khalife; Ziad Rahbani;
Majida El Roumi; Julia Boutros; Georgette Sayegh; Georget Sayegh; Melhem Barakat; Philemon Wehbe; Nasri Shamseddine; Marwan Khoury;
Fares Karam; Fadel Shaker; Yara; Carole Samaha; Adonis; Souad Massi; Emel Mathlouthi; Khaled; Cheb Khaled; Cheb Mami; Cheb Hasni;
Rachid Taha; Idir; Saad Lamjarred; Samira Said; Asma Lamnawar; Douzi; ElGrandeToto; Latifa; Saber Rebai; Balti;
Kadim Al Sahir; Kazem El Saher; Ilham Al Madfai; Nazem Al Ghazali; Saadoun Jaber; Majid Al Mohandis; Hussam Al Rassam; Rahma Riad;
Mohammed Abdu; Talal Maddah; Abadi Al Johar; Abdul Majeed Abdullah; Rashed Al Majed; Rabeh Saqer; Hussain Al Jassmi; Ahlam;
Abdallah Al Rowaished; Nawal El Kuwaitia; Nabil Shuail; Abu Bakr Salem; Balqees; Diana Haddad; Mohammed Wardi; Omar Souleyman;
Lena Chamamyan; Assala Nasri; Asalah; Mayada El Hennawy; Aziza Jalal; Nasser Shamma; Naseer Shamma; Omar Khairat; Simon Shaheen;
Le Trio Joubran; Abdulrahman Mohammed; 47Soul; Autostrad; JadaL; El Morabba3; Aziz Maraka; Bu Kolthoum; El Rass; El Far3i;
Aida Chalhoub; Moaaz Hamed; El Shab Arab; Egyptian Project; Fadia; Tadros Medhat
"""

# In a title written with English letters: 2 points say Arabic on their own, 1 point needs company.
_CLEAR = set("""habibi habiby habibati habibty habibte habeebi 7abibi 7abiby habayeb habib hayati 7ayati omri 3omri albi alby 2albi galbi
wehyatak bahebak bahebek ba7ebak bahibak bahibbak bhebak uhibbuka ashwak elhob inta enta enty enti ennas alhob layali layaly laialy
leilet laylat laylet leila yalla yally wallah wala2 mafish mafeesh 3ala 3alaya 3ayni 3eny ghaltan nassam saaltak kifak bereddak
hawaka hawak kolthoum kulthum gamalak aghani oghniat ya3ni sahran nassini nasseeny mesaharny 3ashan 3ashen 7ob khalas khalass
""".split())
_HINT = set("""el al il ya we wa wel wal fi fel fil min men ala ana leh leih lih fen fein kan kol kull kolo koloh hob hobb hawa qamar
amar qalb alb 3een ein eyoun oyoun leil lail layl nas donia dunya zay zayek mosh mesh msh ma malak malaky habeit sabah kheir salam salaam
nour noor shams bahr alam hayat rooh rouh roh ghir gheir gharam eshq ishq ward baad ba3d dah da di elli illi illy ayoha ayouh
""".split())
_ROMANCE = set("de del la las los mi me tu te su que y con en por para un una dia día corazon corazón amor le les di il della e o do da no".split())
_CHAT = re.compile(r"^(?=.*[a-z]{2})(?=.*[aeiouy])[a-z]*[2357][a-z]+[a-z0-9]*$")        # digits used as letters: wo3ood, 3asas
_NOT_CHAT = re.compile(r"\d(st|nd|rd|th|am|pm|s|x|k|d|min|sec|pac)$")


# The small words of English that no neighbour shares. They are about 40% of English lyrics and next to nothing elsewhere.
_ENGLISH = set("""the and i you my your we he she it is are was be been on to of for with that this what when where who how don't
can can't not but if just like know all up out from at have got get go i'm it's you're i'll i've they them there here his her our will
would could want let now never love one oh or by down too""".split())
_ENOUGH = .13                   # with this share of them, lyrics are English
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")
_ELSEWHERE = set("""del las los una por para para con que mi tu su et les des du une je ne pas qui il mon ton aux und ich nicht der das ein
eine mein della di che non sono são não você meu minha uma saudade amor corazon corazón""".split())
_PERHAPS = set("la le el en y de da do e o un um se te au vie est mia noche día dia vida".split())


def english_share(text: str) -> float | None:
    words = _WORD.findall(text.replace("\u2019", "'").casefold())
    return sum(w in _ENGLISH for w in words) / len(words) if len(words) >= 12 else None


def other_letters(text: str | None) -> bool:
    """Japanese, Russian, Greek and so on. Arabic has its own check."""
    return any(c.isalpha() and ord(c) > 0x24F and not 0x1E00 <= ord(c) <= 0x1EFF and not _LETTERS.match(c) for c in text or "")


def title_elsewhere(title: str | None) -> bool:
    """Whether a title in Latin letters is clearly not English: 'La vie en rose'."""
    words = _WORD.findall(str(title or "").replace("\u2019", "'").casefold())
    if any(w in _ENGLISH for w in words):
        return False
    points = sum(2 for w in words if w in _ELSEWHERE) + sum(1 for w in words if w in _PERHAPS)
    return points + any(ord(c) > 0x7F for w in words for c in w) >= 2


def read_lyrics(db: Database, cancel=None) -> bool:
    """Look at lyrics files that are new or changed. Returns whether anything was learned. The files are only read."""
    known = {r["track_id"]: r["mtime_ns"] for r in db.all("SELECT track_id, mtime_ns FROM lyrics_english")}
    learned, listed = [], set()
    for row in db.all("SELECT id, lyrics_file FROM tracks WHERE missing=0 AND lyrics_file IS NOT NULL"):
        if cancel is not None and cancel.is_set():
            return False
        try:
            stamp = os.stat(row["lyrics_file"]).st_mtime_ns
            listed.add(row["id"])
            if known.get(row["id"]) != stamp:
                words = " ".join(line.text for line in lyrics.read_file(row["lyrics_file"]).lines)
                learned.append((row["id"], stamp, english_share(words)))
        except (OSError, ValueError):
            continue
    gone = [(track,) for track in known.keys() - listed]
    if learned or gone:
        with db.write() as con:
            con.executemany("DELETE FROM lyrics_english WHERE track_id=?", gone)
            con.executemany("INSERT OR REPLACE INTO lyrics_english SELECT id, ?, ? FROM tracks WHERE id=?",
                            [(stamp, share, track) for track, stamp, share in learned])
    return bool(learned or gone)


def languages(db: Database) -> dict[int, str]:
    """The language of every song. Your own decisions about an artist always win."""
    arabic = arabic_tracks(db)
    decided = {r["artist"]: r["language"] for r in db.all("SELECT * FROM artist_language")}
    shares = {r["track_id"]: r["share"] for r in db.all("SELECT track_id, share FROM lyrics_english WHERE share IS NOT NULL")}
    sung: dict[str, Counter] = defaultdict(Counter)
    result, unsure = {}, []
    for song in db.all("SELECT id, title, artist FROM tracks WHERE error IS NULL"):
        key, share = normalize(next(iter(split_artists(song["artist"])), "")), shares.get(song["id"])
        if song["id"] in arabic:
            result[song["id"]] = ARABIC
        elif decided.get(key) in (ENGLISH, FOREIGN):
            result[song["id"]] = decided[key]
        elif share is not None:
            result[song["id"]] = ENGLISH if share >= _ENOUGH else FOREIGN
            sung[key][result[song["id"]]] += 1
        elif other_letters(song["title"]) or other_letters(song["artist"]):
            result[song["id"]] = FOREIGN
        else:
            unsure.append((song, key))
    for song, key in unsure:
        usual = sung[key].most_common(1)[0][0] if sung[key] else FOREIGN if title_elsewhere(song["title"]) else ENGLISH
        result[song["id"]] = usual
    return result


def has_letters(*texts: str | None) -> bool:
    return any(_LETTERS.search(t) for t in texts if t)


def _sound(name: str) -> str:
    """Spelling variants of one Arabic name mostly end up the same: Oum Kalthoum, Umm Kulthum -> mklsm."""
    text = re.sub(r"\b(el|al|ou|abdel|abdul|abd)\b", lambda m: "" if m[0] in ("el", "al") else m[0], name.casefold())
    for old, new in (("th", "s"), ("kh", "x"), ("gh", "g"), ("sh", "c"), ("ch", "c"), ("dh", "d"), ("ph", "f"), ("q", "k"),
                     ("j", "g"), ("z", "s"), ("v", "f"), ("w", "")):
        text = text.replace(old, new)
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[^bcdfgklmnprstx]", "", text))


_NAMES = {normalize(n): n.strip() for n in ARTISTS.replace("\n", " ").split(";") if n.strip()}
_SOUNDS: dict[str, list[str]] = defaultdict(list)
for _key, _name in _NAMES.items():
    if len(_sound(_name)) >= 4:
        _SOUNDS[_sound(_name)].append(_key)


def known_artist(name: str) -> bool:
    key = normalize(name)
    if key in _NAMES or has_letters(name):
        return True
    if " " not in name.strip():
        return False                         # a single word is too little to go by sound
    alike = _SOUNDS.get(_sound(name))
    return bool(alike) and process.extractOne(key, alike, scorer=fuzz.ratio)[1] >= 70 or \
        bool(re.search(r"\b(abdel|abd el|abd al|abdul ?[a-z]{4,}|abo el|abu el|abou el)\b", name.casefold()))


def title_points(title: str | None) -> int:
    """How strongly a title in English letters reads as Arabic; 2 is enough."""
    if has_letters(title):
        return 9
    words = re.findall(r"[^\W_]+", str(title or "").casefold())
    points = sum(2 for w in set(words) if w in _CLEAR) + sum(1 for w in set(words) if w in _HINT)
    points += sum(1 for w in set(words) if w not in _CLEAR and _CHAT.match(w) and not _NOT_CHAT.search(w))
    if any(w in _ROMANCE for w in words):        # El Día De Mi Suerte
        points -= 2
    return points


def arabic_tracks(db: Database) -> set[int]:
    """Ids of all Arabic songs. Your own decisions about an artist always win."""
    songs = db.all("SELECT id, title, artist, album, album_artist, genre FROM tracks WHERE error IS NULL")
    decided = {r["artist"]: r["language"] for r in db.all("SELECT * FROM artist_language")}
    listed: dict[str, list[bool]] = defaultdict(list)
    for row in db.all("SELECT artist, genre FROM spotify WHERE genre<>''"):
        lead = next(iter(split_artists(row["artist"])), "")
        listed[normalize(lead)].append(bool(_GENRES.search(row["genre"])))
    by_artist: dict[str, list[dict]] = defaultdict(list)
    for song in songs:
        song["lead"] = next(iter(split_artists(song["artist"])), "")
        song["points"] = max(title_points(song["title"]), 9 if has_letters(song["artist"], song["album"]) else 0,
                             9 if song["genre"] and _GENRES.search(song["genre"]) else 0)
        by_artist[normalize(song["lead"])].append(song)
    result = set()
    for key, own in by_artist.items():
        if key in decided:
            arabic = decided[key] == ARABIC
        else:
            genres = listed.get(key, [])
            arabic = known_artist(own[0]["lead"]) or sum(genres) * 2 > len(genres) or \
                sum(s["points"] >= 2 for s in own) * 2 > len(own)
        result.update(s["id"] for s in own if arabic or (key not in decided and s["points"] >= 9))
    return result


def decide(db: Database, artist: str, language: str) -> None:
    """File an artist under a language from now on."""
    with db.write() as con:
        con.execute("INSERT OR REPLACE INTO artist_language VALUES (?,?)", (normalize(artist), language))


def moved(db: Database) -> list[dict]:
    """The artists you filed yourself, with the name their songs show."""
    names: dict[str, list] = {}
    for row in db.all("SELECT artist, COUNT(*) songs FROM tracks WHERE missing=0 AND error IS NULL GROUP BY artist ORDER BY songs"):
        lead = next(iter(split_artists(row["artist"])), "")
        entry = names.setdefault(normalize(lead), [lead, 0])
        entry[0], entry[1] = lead, entry[1] + row["songs"]
    found = [{"key": r["artist"], "language": r["language"], "name": names.get(r["artist"], [r["artist"], 0])[0],
              "songs": names.get(r["artist"], ["", 0])[1]} for r in db.all("SELECT * FROM artist_language")]
    return sorted(found, key=lambda a: normalize(a["name"]))


def forget(db: Database, artist: str) -> None:
    """Let CATALOG decide about an artist again."""
    with db.write() as con:
        con.execute("DELETE FROM artist_language WHERE artist=?", (normalize(artist),))


def same_name(first: str, second: str) -> bool:
    """Two English spellings of one Arabic name: 'Oum Kalsoum' and 'Umm Kulthum'."""
    sound = _sound(first)
    return len(sound) >= 4 and sound == _sound(second) and fuzz.ratio(normalize(first), normalize(second)) >= 55
