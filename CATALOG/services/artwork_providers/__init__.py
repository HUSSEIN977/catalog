"""Artwork sources. To add one, subclass ArtworkProvider and list it in active_providers."""
from services.artwork_providers.base import ArtworkProvider
from services.artwork_providers.musicbrainz import MusicBrainzProvider

# Shown as not connected in Settings, so nobody mistakes them for working sources.
PLANNED = ("Fanart.tv", "TheAudioDB")


def active_providers(http) -> list[ArtworkProvider]:
    return [MusicBrainzProvider(http)]
