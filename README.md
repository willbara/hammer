# Hammer

A Linux desktop mod manager for Warhammer 40,000 Darktide under Steam and Proton.

[Installed](previews/installed.png) · [Details](previews/details.png) · [Mod actions](previews/actions.png) · [Compact sidebar](previews/collapsed.png) · [Settings](previews/settings.png) · [Appearance](previews/appearance.png) · [List](previews/list.png) · [Mod settings](previews/mod-settings.png) · [Load order](previews/load-order.png) · [Game tools](previews/game-tools.png) · [Updates](previews/updates.png) · [Trending](previews/trending.png) · [Issues](previews/issues.png) · [Crash report](previews/crash.png) · [Activity](previews/activity.png) · [Game running](previews/running.png) · [Command bar](previews/command-bar.png) · [Launch options](previews/launch-options.png) · [Mod overlap](previews/overlap.png) · [Share a profile](previews/share-profile.png)

## Start

Open **Hammer-x86_64.AppImage**. If FUSE is unavailable, run `./Hammer-x86_64.AppImage --appimage-extract-and-run`. The package targets x86-64 Linux and uses the system's `libarchive.so.13` and `libxml2.so.2` (for Fontconfig). The Python source runs with `python3 app.py` and PySide6.

Hammer looks for the Steam installation and reads the current game's mod folders and load order. With an existing setup, no profile import is needed. Check **Settings** if the game directory is wrong. **Game tools → Set up** walks through the loader, framework, Linux patcher and activation.

The first normal launch caches the local Servo catalogue and sorting files in Hammer's own data folder. Keep the originals available for that first launch. A different data folder can be selected in **Settings**. The original Servo application, profiles, account tokens and sorting files are left alone. Avoid managing the same game in two managers at once. Close Darktide before making changes. Hammer asks first if the game is still running.

## Library

- **Installed** groups enabled and disabled mods. Click a switch to stage a change, then **Apply changes** to write it. Collapse either group, find by name, author or folder, sort, filter, select several mods, or switch to the compact list. Display sorting leaves the game's actual order alone. Hammer remembers the sorting and window size, and refreshes when you return to the window after changing mod folders by hand.
- Click a card to open **Details** on the right. Click another card to change mods, or click the same card again to collapse the panel. When an update is known, **Details** offers it directly. The three-dot button opens **Actions** for saved DMF settings, notes, versions, AML rules, the manifest, Nexus actions, folder, custom cover, restore or removal. The list has a direct settings button. Saved scalar preferences can be edited by mod. Hover a setting to see the original key. Use the raw game settings editor for arrays and complex values.
- **Add mods** accepts folders and archives. You can also drop several archives or a Vortex staging directory onto the window. Review the listed changes. The folder name follows the .mod manifest. Replacement updates replace the entire mod folder, so review local customisations before accepting. Importing a Vortex directory copies the mods it finds and leaves Vortex's deployment, rules and profiles alone.
- **Browse** opens the local catalogue, which works offline. **Trending**, **Popular**, **New** and **Updated** list mods live from Nexus without a login. Trending means the most endorsed mods released in the last 45 days. Press Enter or **Search Nexus** to search the website in the selected order. Nexus thumbnails load in the background and are cached. Local mods and unavailable images use a dark pattern. Set the Nexus URL in a mod's metadata if the association is missing. Turn off covers and live details in **Settings → Nexus Mods**. Lists you open yourself still use the network.
- **Load order** supports dragging, multi-selection, exact positions, and auto-sorting. Auto-sort uses the mandatory list, custom ranking, dependencies, before/after constraints and simple AML arrays. Review the result before applying. Later entries have higher priority. The loader and framework stay out of this file.
- **Details** also shows endorsements, downloads, the last Nexus update and the mods the author lists as required. Images appear when the description includes ones hosted by Nexus. Its public API does not list gallery images, so **Screenshots on Nexus** opens them in the browser.
- **Review installation** shows the old and new version of each mod, the release notes when Nexus has them, and requirements that are not installed. Hammer offers to get missing requirements after installing, and warns before removing a mod that others need.
- **Issues** checks missing, malformed and duplicate entries, dependency order, missing requirements, obsolete mods and incompatible pairs. The checks depend on the installed rules and cannot guarantee runtime compatibility. Review conflicts manually. AML can override the game's load order. **Ignore** (the crossed-out eye) hides a conflict, dependency, priority, obsolete, AML or linked-folder issue you have decided to live with. It no longer counts or warns at launch, and **Ignored** at the bottom of the page brings it back.
- **Issues → Mod overlap** reads the enabled mods' Lua code for hooks and lists game functions that more than one mod changes. DMF runs every hook in turn, so sharing a function is usually fine. **May conflict** means one of them replaces the function outright (hook_origin), so the others' changes to it may not run. The list is a hint for odd behaviour, not a verdict.
- **Game tools → Steam launch options** shows and edits Darktide's options in Steam, with switches for GameMode and MangoHud when they are installed and a choice of script memory (`--lua-heap-mb-size`). Quit Steam before saving: Steam rewrites its settings when it exits. Hammer changes only that one line and keeps a copy of the previous file in `steam-backups`.
- **Stop Darktide**, beside the running status in the sidebar, in the tray menu and in the command bar, asks the game to close and offers to end it at once when it does not. Progress the game has not saved is lost. A session stopped this way is not listed as a crash.
- **Details** shows the installed version and its source. Hammer checks saved records, info.json, the mod manifest, updater/version.lua and the main Lua script’s mod._info table. It reads declarations without running Lua. A saved release verified against an archive applies only while its contents match. When you drop an archive that matches a previously checked mod folder, filename and byte count, Hammer records that Nexus version and shows how it matched. The Nexus file version can differ from a version declared in the included code. A dated local build label is excluded from release comparisons.
- **Updates → Check updates** includes [Darktide Mod Loader](https://www.nexusmods.com/warhammer40kdarktide/mods/19) and [Darktide Mod Framework](https://www.nexusmods.com/warhammer40kdarktide/mods/8) even without a local catalogue. Scheduled checks cover both too. Use **Game tools → Check** beside either component for an individual check. If prompted, log in to Nexus and Hammer resumes the check.
- **Updates → Core components** shows installed and Nexus versions. For a manual install with an unknown version, use **Set version** only if you know the installed release. Use **Files** to review ambiguous downloads. Select the intended updates and review the installation. The loader and framework stay out of the mod load order.
- The three-dot button beside a mod in **Updates**, and **Actions** in its panel, can **Skip** one release or **Pin** the installed one. A skipped mod shows up again with the next release. A pinned mod stays quiet until you unpin it. Both are listed under **Ignored updates**.

## Settings

Search all settings from the top of the page, or open a tab. A preference that holds something unusable falls back to its default.

- **General** sets the opening page, starting minimised, the system tray, the main launch button, what Hammer does after launch, the issue warning, each kind of notification, language and date format. With **Keep in the system tray** on, closing the window leaves Hammer running. Use **Quit** in the tray icon's menu to end it.
- **Appearance** has the accent colour, a true black theme, card size, interface scale and reduced motion. A new scale applies after a restart, which Hammer offers there. It multiplies the desktop's own scale.
- **Library** chooses which changes make an automatic backup and whether they include the game settings. Restoring and switching profiles always save a backup first. A backup before launch is only made when mod files or the load order changed since the last one.
- **Nexus Mods** holds the login, update checks, covers, the download folder and clearing installed archives. Clearing moves an archive from that folder to the trash, and only when everything in it was installed.
- **Your settings** exports, imports or resets preferences. Folder locations, the login, profiles and window size stay out of it.

## When something breaks

- **Issues → Crashes** explains why the game crashed, and says whether the cause is likely, possible or unclear. Hammer reads the last 40 sessions and combines:
  - the error trail, the variables at that moment, and errors or actions of mods in the seconds before
  - the part of the engine that failed and the library it happened in, from the game's dump file, such as DLSS, audio or the graphics layer
  - which mods' scripts change the failing code, use that part of the engine, or name the exact effect or item that failed
  - graphics driver errors and out-of-memory kills in the Linux system log, and how much memory and graphics memory was left
  - new or updated mods and game updates since the last session that ended normally, and whether the mod has worked since
- **Details** lists every clue with things to try. From there, disable the mod, check it for updates, or copy a report for its author. The report leaves out your name and account ids. A cause is a strong hint rather than proof.
- A game that froze or was closed by force is listed without an alert. **Reported by mods** shows errors from the last session that did not stop the game.
- **Problem finder** works for bugs without a clear culprit. It turns part of your mods off, you check the game and answer **Still broken** or **Problem gone**. Eighteen mods take about six tests. Required mods stay on with the mods that need them. Progress survives a restart, and **Stop and restore** brings your setup back. It looks for one mod, and tells you when no single mod explains the problem.
- After you launch, the launch button is replaced by a status: **Starting Darktide…** while Steam and the Fatshark launcher are open, then **Darktide is running** with the play time. It also appears when you start the game from Steam. Hammer does not launch the game a second time while either is shown. If Steam has not responded after 90 seconds, Hammer says so and the button returns.
- **Game tools → Hammer activity** lists what Hammer did, newest first: launches with play time, crashes, installs, updates, removals, mods turned on or off, load order, Nexus downloads and update checks, backups, profiles, changed settings and every problem. Filter by kind or search it. The plain text is in `activity.log` in Hammer's data folder, and the oldest half is dropped above 600 KB. Browsing, account names, keys and download links are not recorded.
- After a crash, Hammer points to the likely cause. When a game update removes the mod patch, a strip offers to turn mods back on.
- Desktop notifications cover updates, finished downloads and crashes while Hammer is in the background. They use `notify-send`, and each kind can be turned off in **Settings → General**. Daily and weekly update checks also run while Hammer stays open.

## Profiles and recovery

The active profile is the live game setup. **New profile** saves a separate copy. **Switch** saves the outgoing setup, backs up the current mods and restores the selected ZIP. **Sync** updates the active saved copy, and **Reset to last sync** rolls back to it. Use **Import copy** for an existing Servo profile. Profiles include managed mod folders, versions for mods and core components, the load order and recognised loader files. Snapshots include disabled autopatcher files and restore their saved enabled or disabled state. They can contain hidden files and local changes. Review profile contents before sharing. With **Mod settings per profile** on (the default), each profile also keeps the mod options from user_settings.config and puts them back when you switch to it. Graphics and other game settings, and Hammer's notes, are shared across profiles.

**Share** turns a profile into a code that lists its mods, their order, their on/off state and Nexus pages, but no files. **Import → Profile code** saves your current setup first, makes the code's profile active, turns off mods it does not list and downloads the missing ones from Nexus. Mods without a Nexus page are named so you can get them another way.

**Backups** offers manual and automatic mod snapshots, which you can delete individually, individual mod recovery, game settings backups and previous load orders. Automatic snapshots are named after the change they precede, such as "Update Solo Play". **Limit automatic backups** sets how many automatic snapshots to keep, 15 by default. Turn it off to keep all of them. The oldest are deleted when the next one is saved. **Space for automatic backups** limits their total size. A snapshot that contains game settings asks whether to restore them too. Manual snapshots are kept separately. The active bundle database is managed separately from profiles. **Launch modded** and **Launch vanilla** set the requested patch state before opening Steam. The state persists after exit. Disable an installed autopatcher in Game tools before using vanilla. The Linux patcher works on a temporary copy. Unpatching requires a matching bundle_database.data.bak.

Hammer stores its own data under `~/.local/share/Hammer`. The `HAMMER_HOME` environment variable changes that directory. For isolated testing, also set a test game path in that directory's settings.json. Merely relocating Hammer's data leaves game detection enabled.

## Nexus

Select **Nexus Mods** in the sidebar and choose **Open Nexus login**. Sign in on the [Nexus API keys page](https://www.nexusmods.com/settings/api-keys) and copy your personal key. Paste it into Hammer and select **Log in**. If the browser fails to open, the copy button beside **Open Nexus login** copies the address. After verification the sidebar shows your name and **Logged in**. Use the same sidebar button to log out. Keys stay in memory unless you choose the desktop keyring, which requires `secret-tool`.

[Nexus single sign-on](https://github.com/Nexus-Mods/sso-integration-demo) needs an application reference issued by Nexus staff. Only set `HAMMER_NEXUS_APP` to an official reference assigned to Hammer. The default build uses the personal key flow.

Public catalogue covers do not need a login. Browsing, searching and live details do not either, and those requests never include your key. File listings, update checks, downloads and collections require a verified account. Hammer does not reuse Servo's OAuth credentials. Hammer reads your download permissions from the Nexus login response. Premium accounts can request direct downloads. Free accounts need website approval per file.

### Update with a free account

1. Select mods under **Updates** and click **Update selected**.
2. In [Nexus downloads](previews/nexus-downloads.png), choose **Open Nexus** for each file. Sign in to the same account in your browser, approve the manager download, and allow the browser to open Hammer. Use **Settings → Nexus Mods → Register NXM** if your desktop is still sending links to a different manager.
3. Each matching link changes its row to **Approved** in the running window. If the link expires, request a fresh one. As an alternative, choose **Manual** and save the archive to your download folder. Hammer looks for the filename and byte count supplied by Nexus, and recognises copies your browser numbered, such as `file(1).zip`. Use the folder button to pick a completed download saved elsewhere.
4. When every file is ready, Hammer continues to the installation review by itself. Check the replacements and select **Install**. To go ahead with only some of them, click **Review ready files**. Closing the list discards unused link approvals. Your downloaded archives stay on disk.

**Files** lists the current release first, then older files by date. A running request or download can be cancelled from the status bar. Closing Hammer stops it too, and asks first during a download. **Settings → Nexus Mods** shows whether Hammer is the handler for Nexus links.

Hammer passes incoming Darktide links to the running instance over a private local socket. The browser may ask before opening Hammer. The download list preview uses a simulated approval. [Nexus API download documentation](https://github.com/Nexus-Mods/node-nexus-api/blob/master/docs/classes/_nexus_.nexus.md#getdownloadurls) and [GraphQL documentation](https://graphql.nexusmods.com/).

NXM registration is optional and changes the desktop's default handler for all games. Hammer accepts Darktide file and collection links only. Paste a link from **Add mods** to avoid changing the system handler. For a collection, create and switch to a separate profile first if desired. Hammer downloads selected Nexus files into the active setup. It does not run custom collection installers or apply third-party collection overrides.

## Desktop integration

Links, folders and Steam requests use the system opener with the desktop's own libraries. Hammer tries `xdg-open` first, then `gio open` if needed. If both fail, the launcher displays the destination and exit details so you can copy it or check default applications.

## Keyboard

| Key | Action |
| --- | --- |
| Ctrl+K | Find any mod, page or action |
| Ctrl+F | Focus search |
| Ctrl+O | Choose archives |
| Ctrl+S | Apply order and toggles |
| Ctrl+Z | Discard the pending order and toggles |
| F5 | Refresh |
| Esc | Close the current panel or menu, exit multi-selection or clear search |

## Development

Tested with Python 3.12 and PySide6 6.8.3 for the packaged build, and Python 3.14 with PySide6 6.11.2 from source. Run the test suite with `python3 -m unittest -v`. The tests work in temporary directories. The 7z fixture uses the system 7z command when available.

Build with PyInstaller 6.17, appimagetool and an x86-64 type 2 AppImage runtime. Supply their paths via the environment.

```sh
PYTHON=/path/to/venv/bin/python APPIMAGETOOL=/path/to/appimagetool \
RUNTIME=/path/to/runtime-x86_64 ./build.sh
QT_QPA_PLATFORM=offscreen ./Hammer-x86_64.AppImage --appimage-extract-and-run --self-test
```

The self-test probes the system KDE opener with `--version` when available, visits every page and settings tab, exercises both mod panels when mods are present, and imports a temporary test archive. It does not launch the game or perform authenticated requests. The screenshots are from an isolated copy with public Nexus thumbnails. No game files or Servo databases are bundled in the executable.

## Scope

Icons are from [Lucide](https://lucide.dev) under the ISC licence, included in `assets/LUCIDE-LICENSE`.

The app interface is English. Local catalogue data supports the supplied translations. Hammer uses a dark theme with adjustable accent colours, its own sorting and backup logic, and API-key authentication. Exact Servo sorting ties, theme and translation options, browser OAuth, self-updates and custom collection installation logic are outside this build. Use trusted mods and loader binaries only. Linked directories and special archive entries are rejected. Extraction is limited to fewer than 50,000 entries and 2 GiB of expanded files per archive.
