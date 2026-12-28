<h1 align="center">
  <img src="src/assets/hammer.svg" width="36" height="36" alt="" align="absmiddle">
  Hammer
</h1>

<p align="center">A Linux mod manager for <strong>Warhammer 40,000: Darktide</strong> on Steam and Proton.</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/GUIDE.md">Guide</a> ·
  <a href="docs/screenshots/">Screenshots</a> ·
  <a href="docs/GUIDE.md#build-the-appimage">Build</a>
</p>

<p align="center">
  <a href="docs/screenshots/installed.png"><img src="docs/screenshots/installed.png" width="800" alt="Hammer’s Installed page: a grid of mods, each with its place in the load order, its version and a switch"></a>
</p>

## Quick start

Hammer runs on **x86-64 Linux** with glibc 2.28 or newer, including SteamOS, and needs `libarchive.so.13`.

[Download Hammer-x86_64.AppImage](https://github.com/willbara/hammer/releases/latest/download/Hammer-x86_64.AppImage) and move it to a folder where it can stay. Then run these commands in that folder.

```sh
chmod +x Hammer-x86_64.AppImage
./Hammer-x86_64.AppImage
```

<details>
<summary>Running without FUSE?</summary>

```sh
./Hammer-x86_64.AppImage --appimage-extract-and-run
```

</details>

**Already have mods?** Hammer reads your installed mods and load order automatically. Choose **Launch modded** to play.

## Your first mod

Close Darktide before making changes. Use one mod manager at a time.

1. **Set up the game.** If Hammer missed your installation, choose the folder containing `binaries/Darktide.exe` in **Settings → Locations**. Follow [Game tools → Set up](docs/screenshots/setup.png) to install the loader, framework and Linux patch tool.
2. **Add a mod.** Drop a trusted archive or folder onto Hammer. Review the changes, then select **Install**. Replacing a mod replaces its entire folder, including local edits.
3. **Play.** Check that the mod is on in **Installed**. If you change a switch, select **Apply changes**. Then choose **Launch modded**.

## Find your way around

| Task | Open |
| --- | --- |
| Reorder mods or sort by dependencies | [Load order](docs/GUIDE.md#load-order) |
| Find mods and install updates | [Browse and Nexus Mods](docs/GUIDE.md#nexus-mods) |
| Switch setups or share a mod list | [Profiles](docs/GUIDE.md#profiles) |
| Restore a mod or an earlier load order | [Backups](docs/GUIDE.md#backups) |
| Investigate a crash or conflict | [Issues](docs/GUIDE.md#troubleshooting) |

Press <kbd>Ctrl</kbd> + <kbd>K</kbd> to find any mod, page or action. [All shortcuts](docs/GUIDE.md#keyboard-shortcuts)

---

Hammer is free software under the [GNU General Public License v3.0 or later](LICENSE).

Icons by [Lucide](https://lucide.dev) · [Licence](src/assets/LUCIDE-LICENSE)
