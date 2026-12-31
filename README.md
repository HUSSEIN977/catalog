# CATALOG

CATALOG and Song Swipe are two Windows apps for working through a local music library. Song Swipe helps you decide what to keep. CATALOG helps you tag, browse, and organize what stays. The Y1 Simulator previews how those files will appear on a Rockbox-style player.

## Download for Windows

[Download the CATALOG Windows bundle](https://github.com/HUSSEIN977/catalog/releases/download/catalog-0.13.0/CATALOG-Windows-with-Y1.zip) and extract it to a folder. It includes CATALOG, **Catalog Launcher.bat**, **Song Swipe.exe**, the **Y1 Simulator**, and this guide.

## CATALOG

- Browse albums on a vinyl shelf or in a color-coded grid. Filter by language, genre, mood, or decade, and set the order of genre groups.
- Open an album within the grid to play songs or add them to Liked Songs.
- Match genres from a CSV to songs already in your library. Review genre changes before writing them into your music files.
- Edit tags and lyrics, review duplicates, and preview organized copies before exporting them to a separate folder.

![CATALOG shelf with a selected record and its track list](docs/catalog-shelf.png)

![CATALOG vinyl grid grouped by genre with colored records and filter controls](docs/catalog-vinyl-grid.png)

The screenshots show a demo library.

### Start CATALOG

Install Python 3.13 for Windows. Open PowerShell in the extracted folder and run these commands once.

    py -3.13 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt

Double-click **Catalog Launcher.bat**, then choose your music folder. CATALOG creates its local database when it first runs.

## Song Swipe

Open **Song Swipe.exe** and choose a music folder. Swipe right to keep a song or left to mark it as junk. Marked files stay where they are until you empty the **Junk** tab into the Recycle Bin.

![Song Swipe start screen with the Choose music folder button and swipe instructions](docs/song-swipe.png)

## Y1 Simulator

Run the Python setup above once, then double-click **Start Y1 Simulator.bat** in the extracted folder.

- Choose **My library, as CATALOG would send it** to preview the layout from CATALOG's Organize settings. First add a library in CATALOG.
- Choose **A real folder or memory card** to browse and play your own files from a folder you select. You can use this mode without scanning a CATALOG library.
- Use **Up/Down** to browse, **Enter** to select, **Esc** to go back, and **Space** to play or pause.
