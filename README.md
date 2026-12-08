# Info Explorer

**Expose. Explore. Explain.**

Info Explorer is a read-only browser for locally installed GNU Info manuals, combining a searchable node inventory with native Info text, full-text search and local cross-reference navigation.

Current release: **0.0.3**

Repository: <https://github.com/linspectacles/info-explorer>

<p align="center">
  <a href="https://github.com/linspectacles/linspectacles/blob/main/screenshots/applets/info-explorer.png">
    <img
      src="https://raw.githubusercontent.com/linspectacles/linspectacles/main/screenshots/applets/info-explorer.png"
      alt="Info Explorer screenshot"
      width="900"
    >
  </a>
</p>

## Overview

Info Explorer answers a focused question: **which GNU Info manuals and nodes are available on this Linux system, and how can they be searched and read?**

The applet reads locally installed Info sources and presents their formatted node contents. It does not obtain missing manuals from the internet or infer documentation that is not available from its sources.

## Highlights

- Explicit **Scan Info Manuals** acquisition from local Info directories.
- Native Info node text, with the original Repolindo reader colour schemes and Info reference highlighting.
- Unified search across manual names, node names, descriptions and indexed contents.
- Category filtering and a resizable Horizontal / Vertical inventory and reader layout.
- Local manual and node cross-reference navigation, Top / Previous / Up / Next, session-only reading history, favourites and Find within the displayed node.
- Persistent local catalogue and search index, with cancellable scanning and reuse of unchanged cached node bodies and search entries.

## Data sources and acquisition

- `INFOPATH` and conventional local Info directories, including `/usr/local/share/info/`, `/usr/share/info/`, `/usr/local/info/` and `/usr/info/`.
- Locally installed Info files, including supported compressed and indirect split sources and symbolic links resolved within configured roots.
- Local `dir` menus and embedded `INFO-DIR-SECTION` / `START-INFO-DIR-ENTRY` metadata for categories and descriptions. Exact node entries take precedence over manual-level metadata; missing descriptions remain blank.
- A user-local SQLite catalogue and full-text index derived from formatted Info node contents.

Full-text search uses SQLite FTS5 where available, with word and phrase matching as a fallback. Unresolvable aliases and acquisition failures are not treated as successfully acquired nodes.

The first scan is initiated explicitly through **Scan Info Manuals**. During acquisition, **Stop Scan** allows cancellation. A completed scan can be repeated through **Scan Again** to reflect changes to the installed Info files. The previous valid catalogue remains available during scanning and is retained if a replacement scan is cancelled or fails.

## Interface

Info Explorer follows the LinSpectacles inventory and splitter conventions, using a dedicated Info Reader in place of Metadata Details. A single search field operates across the acquired catalogue and indexed Info node contents, while the Category selector filters the available records. Selecting a node displays its formatted text, with the source filepath in the reader heading.

The applet's **Options** surface provides **Configuration**, **Sources**, **Export** and **About**. Configuration includes reader colours, font size, panel layout and scan controls. Sources documents the actual local acquisition interfaces and the directories and metadata acquisition results recorded by the last completed scan. Export supports selectable inventory fields in Plain Text, CSV, JSON and Markdown, or the selected Info node in Plain Text.

Reader palettes and search query parsing are derived from [Repolindo](https://github.com/brunonlinespace/repolindo); the original reader palettes are retained independently of the application theme.

## Read-only and scope boundaries

Info Explorer reads existing local Info sources without elevated privileges. It does not install packages, modify Info sources, download documentation or perform online repository harvesting. The generated catalogue and formatted node text are stored in a user-local cache; original Info files are not copied into a harvested library.

## Useful keyboard shortcuts

| Command | Shortcut |
| --- | --- |
| Show / hide Info Reader panel | `F3` |
| Toggle Horizontal / Vertical layout | `Ctrl+L` |
| Scan / stop scan | `Shift+F5` |
| Options | `Ctrl+/` |
| Find in node | `Ctrl+F` |
| Next match | `Ctrl+G` |
| Previous match | `Ctrl+Shift+G` |
| Back | `Alt+Left` |
| Forward | `Alt+Right` |
| Toggle favourite | `Ctrl+D` |

## Running from source

The supplied source is directly runnable on Linux. The Python-side requirements are:

- Python 3.10 or later.
- PyQt6 for the graphical interface.

Create a local virtual environment if you do not already have the required Python packages in the environment you want to use:

The standalone launcher imports the `linspectacles_info_explorer` package. If your extracted source folder has a different name (for example, `info-explorer-main` after downloading from GitHub), rename it to `linspectacles_info_explorer` first. Run the following commands from its parent directory:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install PyQt6
python3 linspectacles_info_explorer/standalone.py
```

Linux commands and local files mentioned in **Data sources and acquisition** are applet-specific runtime inputs. The applet parses formatted Info files directly; the GNU Info executable is not required. Available compression support depends on the local installation; zstd and legacy `.Z` require local decompressors. SQLite FTS5 enables ranked full-text search.

## LinSpectacles Hub

This applet can run independently, but it can also be installed and used inside **[LinSpectacles Hub](https://github.com/linspectacles/linspectacles-hub)**.

LinSpectacles Hub is the optional workbench for the LinSpectacles applet family. It provides shared applet discovery, navigation and management while each applet remains independently runnable.

To install a portable or user applet through the Hub, open **Configuration... → Applets** and add the applet ZIP. Once discovered, the applet can be enabled and opened from the Hub navigation.

System-installed applets are discovered by the Hub from its system applet store and remain managed by the system package manager.

## Source layout and LinSpectacles integration

The applet source is contained in:

```text
linspectacles_info_explorer/
├── __init__.py
├── applet.json
├── LICENSE
├── README.md
├── standalone.py
└── info_explorer/
    ├── __init__.py
    ├── _support.py
    ├── applet.py
    ├── discovery_engine.py
    ├── export_engine.py
    ├── icon.png
    ├── library_engine.py
    ├── reader.py
    ├── search_engine.py
    └── qa/
        ├── test_backend.py
        └── test_export_safety.py
```

`applet.json` defines the applet's LinSpectacles identity and integration metadata. `standalone.py` provides direct standalone launching, while the applet entrypoint allows the same Info browser to run inside LinSpectacles Hub.

## Configuration

Presentation preferences and favourites are persisted through Qt user-scope settings for `brunonlinespace/Info Explorer`. Reading history is kept only for the current session. The generated catalogue and index are stored under `$XDG_CACHE_HOME/brunonlinespace/info-explorer/`, defaulting to `~/.cache/brunonlinespace/info-explorer/`. Removing the cache requires a new scan and does not remove installed Info files.

## Scope

Info Explorer is intentionally specialist. Linux manpages, general package documentation, kernel documentation collections, and online documentation acquisition remain outside this release. The reader is not a complete GNU Info terminal emulator. The applet does not replace other LinSpectacles inspectors or the Encyclopedia.

## License

GNU General Public License v3.0 or later. See [`LICENSE`](LICENSE).

## Links

- LinSpectacles organisation: <https://github.com/linspectacles/>
- LinSpectacles Hub: <https://github.com/linspectacles/linspectacles-hub>
- LinSpectacles Fedora COPR: <https://copr.fedorainfracloud.org/coprs/brunonlinespace/linspectacles/>
- Repository: <https://github.com/linspectacles/info-explorer>
- Issues: <https://github.com/linspectacles/info-explorer/issues>

<p align="center">
  <a href="https://github.com/linspectacles/info-explorer">
    <img
      src="info_explorer/icon.png"
      alt="Info Explorer"
      width="256"
    >
  </a>
</p>
