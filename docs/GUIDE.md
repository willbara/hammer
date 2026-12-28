# Hammer user guide

[← Quick start](../README.md#quick-start) · [Library](#library) · [Nexus Mods](#nexus-mods) · [Profiles](#profiles) · [Troubleshooting](#troubleshooting) · [Development](#run-from-source)

## Library

[Installed](screenshots/installed.png) shows enabled and disabled mods. Select a card to open [Details](screenshots/details.png), or use its three-dot menu for [Actions](screenshots/actions.png). From there you can edit [mod settings](screenshots/mod-settings.png), add notes, change artwork or restore a mod.

- **Install** by dropping folders, archives or a Vortex staging directory onto Hammer. Vortex imports copy the mods and leave the original deployment, rules and profiles alone. Review replacements carefully. Installing a replacement overwrites the whole mod folder. Hammer names any mod whose files changed since it installed them, because those changes would be lost.
- **New downloads** are offered at the top of the window when a mod archive arrives in your download folder. Turn this off in **Settings → Nexus Mods**.
- **Enable or disable** several mods, then select **Apply changes** to save them together. Until then, **Ctrl+Z** takes back one change at a time and **Ctrl+Shift+Z** repeats it. After you install, update or remove a mod, the notice at the bottom has its own **Undo** button for a few seconds if Hammer made a backup. **Ctrl+Z** uses it too when nothing else is pending. Installations that include loader files, a sort order or a mod framework you did not have yet have no Undo. Use [Backups](#backups) for the loader files. Hammer never removes the framework, because other mods need it.
- **Select several mods** with Shift+click for a range or Ctrl+click for one more. `Ctrl+A` selects all of them and `Delete` removes the selected ones after a question.
- **Reset a mod** to its default settings with **Reset to defaults** in its [mod settings](screenshots/mod-settings.png). Presets and positions it saved are reset too. Hammer backs up your settings first.
- **Copy mod list** in the **More** menu copies your mods in load order with their versions, ready to paste in a chat or bug report.
- **Group** mods under a name of your own, such as "Solo testing" or "Visuals". Select several mods and choose **Group**, or use **Add to a group** in a mod's Actions. Each group gets its own heading on Installed, where you can enable or disable all of it. Groups never change any files.
- **Find a mod** by name, folder or author. Switch to [list view](screenshots/list.png) for a denser layout. Sorting this view leaves the game's load order alone.
- **Moving from Servo?** Hammer doesn't need it. Hammer 1.15 copies the Nexus links of your installed mods and Servo's conflict rules about them into its own files once, then moves the old copies to `servo-legacy` in Hammer's data folder.

### Load order

In [Load order](screenshots/load-order.png), drag entries into place, enter an exact position or select **Auto-sort**. Search jumps to a mod, and Enter goes to the next match. You can also drag cards on **Installed** when it is sorted by load order. Each card stays under its own heading. Review the result and select **Apply changes**. Later entries have higher priority. The loader and framework stay out of the list.

Auto-sort keeps your order and moves only the mods that your rules or their .mod files place elsewhere. Select **Sorting rules** on this page, or **Rules for this mod** in a mod's Actions, to add or remove rules: one mod loads before another, requires another, conflicts with another or is obsolete. Issues warns about broken rules.

A **sort order file** such as `english_sort_order.txt` ranks mods by folder name, one per line, with `#` comment lines. Import one from **Sorting rules**, or drop the file or an archive containing it onto Hammer. Auto-sort then puts the listed mods first, in the file's order, followed by the rest. Rules still apply on top. Hammer keeps its own copy, which you can edit or remove in the same place. Auto Mod Loading (AML) can override this order. Check [AML rules](screenshots/aml.png) if the game loads mods in a different sequence.

## Launch options

**Launch modded** and **Launch vanilla** change the game's patch state before opening Steam. That state persists after exit. For vanilla play, disable any autopatcher in [Game tools](screenshots/game-tools.png) first. Unpatching requires a matching `bundle_database.data.bak`.

- If a game update disabled mods, select **Turn mods on** or revisit [Game tools → Set up](screenshots/setup.png).
- Quit Steam before saving [Steam launch options](screenshots/launch-options.png). Steam rewrites its settings on exit. Hammer keeps a copy of the previous file in `steam-backups`.
- **Restart Darktide** and **Stop Darktide** appear beside the game's status while it runs. Both ask the game to close, and unsaved progress is lost. Restart then starts it again the same way, which loads your mod changes.

## Nexus Mods

[Browse](screenshots/trending.png) lists Nexus Mods and opens on Trending. You can search Nexus, view details and switch lists without signing in. File listings, update checks, downloads and collections require a verified account.

### Connect your account

Open **Nexus Mods → Open Nexus login**. Copy your [personal API key](https://www.nexusmods.com/settings/api-keys), paste it into Hammer and select **Log in**. Hammer keeps the key in memory unless you choose the desktop keyring, which requires `secret-tool`.

### Update mods

With a free account, first select **Settings → Nexus Mods → Register NXM**, so that the download buttons on the website open in Hammer. [Browser links](#browser-links-and-collections) explains what this changes.

1. Open [Updates](screenshots/updates.png) and select **Check updates**. Hammer also checks the [Darktide Mod Loader](https://www.nexusmods.com/warhammer40kdarktide/mods/19) and [Darktide Mod Framework](https://www.nexusmods.com/warhammer40kdarktide/mods/8).
2. Choose the mods you want and select **Update selected**. Premium accounts can download directly. With a free account, choose **Open Nexus** for each file in [Nexus downloads](screenshots/nexus-downloads.png) and approve it in your browser using the same account.
3. Review the versions and requirements, then select **Install**. If some files fail, Hammer names them and offers the rest. If a link expires, request another or choose **Manual** and save the archive to your download folder.

Use **Skip** to ignore one release or **Pin** to keep the current version until you unpin it. Find both under **Ignored updates**. The loader and framework stay under **Core components** with a badge instead. When a mod has several main files on Nexus, Hammer cannot tell which one is yours. Select **Files** beside the mod to choose one.

Daily and weekly checks retry temporary server errors on the next half-hour check while Hammer is open.

### Browser links and collections

**Settings → Nexus Mods → Register NXM** changes the desktop's default handler for Nexus links **across all games**. Hammer accepts Darktide links only. To keep your existing handler, use **Add mods → Paste NXM link**. The links open the AppImage from where it was when you registered it. If you move or rename the file, select **Register again**.

Collections install into the active setup. Switch to a separate profile first if you want to keep the collection separate. Hammer skips custom collection installers and third-party overrides.

## Profiles

The active profile is your live game setup. In [Profiles](screenshots/profiles.png), **New profile** saves a separate copy. **Switch** lists what changes, including mods it adds turned off and files that differ within the same version. It saves the outgoing setup and makes a backup, then replaces your mod folders, local edits included. **Sync** updates the saved copy of your active profile. **Reset to last sync** goes back to that copy, mod settings included. Finish or stop the problem finder before you save or change profiles, or restore a full backup or load order.

By default, each profile keeps its own mod settings. Graphics settings, other game settings and Hammer notes are shared.

- [Share](screenshots/share-profile.png) creates a code containing mod names, order, enabled states, Nexus pages and exact file IDs when known. It contains no mod files. Older saved profiles may lack file IDs.
- **Import → Profile code** saves your setup, activates the imported profile and disables unlisted mods. Hammer can download missing Nexus mods. Install local mods separately.
- **Export ZIP** includes the mod files, your mod settings, and possibly hidden files and local edits. Review the archive before sharing it.

## Backups

Use [Backups](screenshots/backups.png) to recover a single mod, a full backup, game settings or an earlier load order. The newest three are listed first, and **Show** opens the older ones. **Mods inside** lists the mods and versions in a backup and restores a single one. Hammer backs up your current mods before it restores anything, and asks before restoring game settings.

**Backup settings** on the same page control when Hammer saves a backup and how much space backups can use. Hammer keeps 15 automatic backups by default. Backups you make or name yourself are marked **Kept** and never deleted automatically. Use **Name and keep** in a backup's menu to keep an automatic one.

### Play history

**Game tools → Play history** lists your sessions: where you played, how long, how each one ended and what changed since the one before. **Go back to this setup** turns the same mods on again. It shows every change first and never removes a mod.

Hammer writes down the load order and versions when the game starts while Hammer is open. For those sessions it also restores the order, and older versions if a backup has them. For other sessions it only knows which mods were on.

## Troubleshooting

| Symptom | What to try |
| --- | --- |
| A mod is missing or loads too early | Check [Issues](screenshots/issues.png) for missing requirements, duplicate entries and ordering problems. |
| Two mods change the same behaviour | Open [Mod overlap](screenshots/overlap.png). Shared hooks are common. **May conflict** flags a mod that replaces a function outright. |
| Darktide crashed | Open [Issues → Crashes](screenshots/crash.png). Crashes with the same problem share one entry, which also says whether it came back. Review the evidence and suggested checks before disabling a suspected mod. When Hammer can verify an update before the session, **Go back** offers an earlier version from your backups. Choose **Restore only** to keep getting updates or **Restore and skip** to ignore that release. **Report to author** copies a report and opens the mod's bug page. Hammer filters known player names, account IDs and home paths, and shows `…` for values that could name someone. Check the report for personal details before posting it. |
| It worked before | Open **Game tools → Play history** and go back to the last setup that went well. |
| Darktide closed without a crash report | Issues says so when the game wrote no log, with what the system recorded if anything. |
| A bug has no obvious cause | Start **Problem finder** in Issues. It tests the likeliest mods first. Play, then answer **Still broken** or **Problem gone**. When you look for a crash, Hammer reads the game's log and suggests the answer. **Take back answer** returns to the test before. **Stop and restore** brings back your setup. |
| Something changed unexpectedly | Search [Game tools → Hammer activity](screenshots/activity.png) for installs, updates, launches and errors. |

Found a bug in Hammer? [Report it on GitHub](https://github.com/willbara/hammer/issues) with what you did and the matching lines of `activity.log`. Check the lines for personal details first, such as folder names.

Ignoring an issue suppresses its launch warning. Restore it from **Issues → Ignored**. Crash reports and overlap checks offer clues, and some problems involve several mods.

## Settings and data

Search [Settings](screenshots/settings.png) for any preference. [Appearance](screenshots/appearance.png) covers colours, scale and card size. If you keep Hammer in the system tray, select **Quit** from its tray menu to exit.

Hammer stores profiles, backups, cached files and `activity.log` in `~/.local/share/Hammer`. Open it from **Settings → Locations**. If one of its own files is damaged or has values Hammer cannot use, Hammer keeps a copy with `damaged` in its name and carries on with what it can read. Exporting preferences excludes folder paths, login details, profiles and window size.

## Keyboard shortcuts

Change these in [Settings → Shortcuts](screenshots/shortcuts.png), where more actions can get one. `Ctrl+A`, `Delete` and `Esc` are fixed. The command bar shows the keys beside each action.

| Shortcut | Action |
| --- | --- |
| `Ctrl+K` | Open the [command bar](screenshots/command-bar.png) |
| `Ctrl+F` | Search the current page |
| `Ctrl+O` | Choose archives |
| `Ctrl+S` | Apply pending switches and load order |
| `Ctrl+Z`, `Ctrl+Shift+Z` | Undo or redo one pending change. `Ctrl+Z` also takes back a mod you just installed or removed |
| `Ctrl+M` | Select several mods |
| `Ctrl+A`, `Delete` | Select all mods on Installed, or remove the selected ones |
| `Ctrl+U` | Check for updates |
| `Ctrl+B` | Back up mods |
| `Ctrl+Shift+V` | Paste an NXM link |
| `Ctrl+Enter` | Launch modded |
| `Ctrl+1` to `Ctrl+8` | Open a page from the sidebar |
| `Ctrl+H` | Open Play history |
| `Ctrl+,` | Open Settings |
| `Ctrl+\` | Collapse or expand the sidebar |
| `F5` | Refresh |
| `Esc` | Close a panel or menu, leave multi-selection or clear search |

## Run from source

With Python and PySide6 installed, run `python3 src/app.py` from the project folder. Run the tests with `python3 -m unittest discover -s tests -v`. The tests use temporary directories. The 7z fixture uses the system `7z` command when available.

For an isolated manual test, set `HAMMER_HOME` to a temporary directory **and** set `game` in its `settings.json` to a test game folder. Changing `HAMMER_HOME` alone leaves game detection enabled.

### Build the AppImage

The packaged build uses Python 3.12, PySide6 6.8.3, PyInstaller 6.17, appimagetool and an x86-64 type 2 runtime. The [build script](../build.sh) uses `strip`, `readelf` and `objdump` to trim the package and check its shared libraries. Common desktop libraries come from the system, so the package does not depend on how new the build computer is. The first build downloads a few small X11 libraries from Debian and needs `curl`, `ar` and `tar`.

```sh
PYTHON=/path/to/venv/bin/python \
APPIMAGETOOL=/path/to/appimagetool \
RUNTIME=/path/to/runtime-x86_64 \
LICENSES=/path/to/licenses ./build.sh
```

The AppImage and its `SHA256SUMS` file are written to `dist/`.

With the isolated test setup above, run the packaged self-test to check the pages, settings tabs and archive import.

```sh
QT_QPA_PLATFORM=offscreen ./dist/Hammer-x86_64.AppImage --appimage-extract-and-run --self-test
```
