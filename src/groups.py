# SPDX-License-Identifier: GPL-3.0-or-later
"""Your own groups of mods on Installed. A group is a name kept with each of its mods, so it never touches files."""

from journal import names as listed
from library import dump

LENGTH = 40


class Groups:
    def group_names(self):
        """Groups with at least one installed mod."""
        return sorted({g for n in self.lib.order if (g := self.lib.group(n))}, key=str.casefold)

    def group_members(self, group):
        return [n for n in self.lib.order if self.lib.group(n) == group]

    def choose_group(self, names):
        """Pick a group for some mods, or make one."""
        names = [n for n in names if n in self.lib.order]
        if not names:
            return
        current = {self.lib.group(n) for n in names}
        items = [
            (g, lambda g=g: self.set_group(names, g), "check" if current == {g} else "")
            for g in self.group_names()
        ]
        if items:
            items.append(None)
        items.append(("New group…", lambda: self.new_group(names), "plus"))
        if current != {""}:
            items.append(("Take out of its group", lambda: self.set_group(names, ""), "close"))
        self.menu(items)

    def group_name(self, title, text=""):
        """Ask for a name. An existing group with other capitals keeps its spelling."""
        name, ok = self.ask_text(title, "Group name, such as Solo testing or Visuals", text=text)
        name = " ".join(name.split())[:LENGTH]
        if not ok or not name:
            return ""
        same = (g for g in self.group_names() if g.casefold() == name.casefold() and g != text)
        return next(same, name)

    def new_group(self, names):
        if name := self.group_name("New group"):
            self.set_group(names, name)

    def set_group(self, names, group):
        for n in names:
            entry = self.lib.meta.setdefault(n, {})
            if group:
                entry["group"] = group
            else:
                entry.pop("group", None)
        dump(self.lib.root / "metadata.json", self.lib.meta)
        titles = listed(map(self.lib.title, names), 6)
        self.log("Mods", f"Put {titles} in the group {group}" if group else f"Took {titles} out of its group")
        if self.selecting:
            self.selecting = False
            self.selection.clear()
        self.redraw()

    def rename_group(self, group):
        name = self.group_name("Rename group", group)
        if name and name != group:
            self.set_group([n for n in self.lib.meta if self.lib.group(n) == group], name)

    def drop_group(self, group):
        self.set_group([n for n in self.lib.meta if self.lib.group(n) == group], "")

    def group_menu(self, group):
        self.menu(
            [
                *self.bulk_actions(self.group_rows[group][0]),
                None,
                ("Rename group", lambda: self.rename_group(group), "edit"),
                ("Select its mods", lambda: self.select_group(group), "select"),
                None,
                ("Remove group, keep its mods", lambda: self.drop_group(group), "close"),
            ]
        )

    def select_group(self, group):
        if not self.selecting:
            self.select_mode()
        self.selection = set(self.group_members(group)) & set(self.visible)
        self.update_selection()
