#
# Copyright (C) by Klaas Freitag <freitag@owncloud.com>
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY
# or FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License
# for more details.

import os
import urllib.parse
import socket
import tempfile

from gi.repository import GObject, GLib, Nautilus

appname = "ownCloud"

print("Initializing " + appname + "-client-nautilus extension")


def get_local_socket_dir():
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir and os.path.isdir(runtime_dir):
        return runtime_dir
    return tempfile.gettempdir()


class SocketConnect(GObject.GObject):
    def __init__(self):
        GObject.GObject.__init__(self)
        self.connected = False
        self.registered_paths = {}
        self._watch_id = 0
        self._sock = None
        self._listeners = [self._update_registered_paths, self._get_version]
        self._remainder = b""
        self.protocolVersion = "1.0"
        self.nautilusVFSFile_table = {}

        self._connectToSocketServer()
        GLib.timeout_add_seconds(5, self._connectToSocketServer)

    def reconnect(self):
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
        self.connected = False
        if self._watch_id:
            GLib.source_remove(self._watch_id)
            self._watch_id = 0
        GLib.timeout_add_seconds(5, self._connectToSocketServer)

    def sendCommand(self, cmd):
        if self.connected:
            try:
                self._sock.sendall(cmd.encode("utf-8"))
            except Exception as e:
                print("Disconnected from socket:", e)
                self.reconnect()
        else:
            print("Cannot send, not connected!")

    def addListener(self, listener):
        self._listeners.append(listener)

    def _connectToSocketServer(self):
        try:
            self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock_file = os.path.join(get_local_socket_dir(), appname, "socket")
            print("Socket File: " + sock_file)
            self._sock.connect(sock_file)
            self._sock.setblocking(False)
            self.connected = True
            print("Setting connected to %r" % self.connected)
            self._watch_id = GLib.io_add_watch(
                self._sock, GLib.IO_IN, self._handle_notify
            )
            print("Socket watch id: " + str(self._watch_id))

            self.sendCommand("VERSION:\n")
            self.sendCommand("GET_STRINGS:\n")
            return False
        except Exception as e:
            print("Could not connect to unix socket " + sock_file + ". " + str(e))
        return True

    def _handle_notify(self, source, condition):
        try:
            data = source.recv(4096)
        except BlockingIOError:
            return True
        except Exception as e:
            print("Socket recv error:", e)
            self.reconnect()
            return False

        if len(data) == 0:
            self.reconnect()
            return False

        data = self._remainder + data
        lines = data.split(b"\n")
        self._remainder = lines.pop()
        for line in lines:
            self._handle_server_response(line.decode("utf-8"))
        return True

    def _handle_server_response(self, line):
        parts = line.split(":")
        action = parts[0]
        args = parts[1:]

        for listener in self._listeners:
            listener(action, args)

    def _update_registered_paths(self, action, args):
        if action == "REGISTER_PATH":
            self.registered_paths[args[0]] = 1
        elif action == "UNREGISTER_PATH":
            self.registered_paths.pop(args[0], None)
            if not self.registered_paths:
                self.nautilusVFSFile_table.clear()

    def _get_version(self, action, args):
        if action == "VERSION":
            self.protocolVersion = args[1]


socketConnect = SocketConnect()


class MenuExtension(GObject.GObject, Nautilus.MenuProvider):
    def __init__(self):
        GObject.GObject.__init__(self)
        self.strings = {}
        socketConnect.addListener(self.handle_strings)

    def handle_strings(self, action, args):
        if action == "STRING":
            self.strings[args[0]] = ":".join(args[1:])

    def check_registered_paths(self, filename):
        topLevelFolder = False
        internalFile = False
        for reg_path in socketConnect.registered_paths:
            if filename == reg_path:
                topLevelFolder = True
                break
            if filename.startswith(reg_path):
                internalFile = True
                if filename == os.path.join(
                    reg_path, ".owncloudsync.log"
                ) or filename.endswith("_conflict"):
                    internalFile = False
                break
        return (topLevelFolder, internalFile)

    def get_file_items(self, *args):
        files = args[-1]
        if len(files) != 1:
            return
        file = files[0]
        if file.get_uri_scheme() != "file":
            return
        filename = urllib.parse.unquote(file.get_uri()[7:])
        topLevelFolder, internalFile = self.check_registered_paths(filename)
        if not internalFile and not topLevelFolder:
            return

        if not socketConnect.connected:
            return

        menu = Nautilus.MenuItem(
            name="Nautilus::" + appname + "_menu",
            label=appname,
            tip="Options for " + appname,
        )
        submenu = Nautilus.Menu()
        menu.set_submenu(submenu)

        if internalFile:
            item_share = Nautilus.MenuItem(
                name="Nautilus::" + appname + "_share",
                label=self.strings.get("SHARE_MENU_TITLE", "Share..."),
                tip="Share via " + appname,
            )
            item_share.connect("activate", self.cmd_share, filename)
            submenu.append_item(item_share)

            item_copy_priv = Nautilus.MenuItem(
                name="Nautilus::" + appname + "_copy_private_link",
                label=self.strings.get(
                    "COPY_PRIVATE_LINK_MENU_TITLE", "Copy private link to clipboard"
                ),
                tip="Copy private link",
            )
            item_copy_priv.connect("activate", self.cmd_copy_private_link, filename)
            submenu.append_item(item_copy_priv)

            item_email_priv = Nautilus.MenuItem(
                name="Nautilus::" + appname + "_email_private_link",
                label=self.strings.get(
                    "EMAIL_PRIVATE_LINK_MENU_TITLE", "Send private link by email..."
                ),
                tip="Email private link",
            )
            item_email_priv.connect("activate", self.cmd_email_private_link, filename)
            submenu.append_item(item_email_priv)

        return [menu]

    def cmd_share(self, item, filename):
        socketConnect.sendCommand("SHARE:" + filename + "\n")

    def cmd_copy_private_link(self, item, filename):
        socketConnect.sendCommand("COPY_PRIVATE_LINK:" + filename + "\n")

    def cmd_email_private_link(self, item, filename):
        socketConnect.sendCommand("EMAIL_PRIVATE_LINK:" + filename + "\n")


class SyncStateExtension(
    GObject.GObject, Nautilus.ColumnProvider, Nautilus.InfoProvider
):
    def __init__(self):
        GObject.GObject.__init__(self)

        self.Emblems = {
            "OK": [appname + "_ok"],
            "OK+SWM": [appname + "_ok", appname + "_shared"],
            "SYNC": [appname + "_sync"],
            "SYNC+SWM": [appname + "_sync", appname + "_shared"],
            "NEW": [appname + "_sync"],
            "NEW+SWM": [appname + "_sync", appname + "_shared"],
            "IGNORE": [appname + "_warn"],
            "IGNORE+SWM": [appname + "_warn", appname + "_shared"],
            "ERROR": [appname + "_error"],
            "ERROR+SWM": [appname + "_error", appname + "_shared"],
            "NOP": [],
        }

        socketConnect.addListener(self.handle_commands)

    def find_item_for_file(self, path):
        return socketConnect.nautilusVFSFile_table.get(path)

    def askForOverlay(self, file):
        if file.endswith("/"):
            file = file[:-1]
        if os.path.isdir(file):
            if self.find_item_for_file(file):
                socketConnect.sendCommand("RETRIEVE_FOLDER_STATUS:" + file + "\n")
        elif os.path.isfile(file):
            if self.find_item_for_file(file):
                socketConnect.sendCommand("RETRIEVE_FILE_STATUS:" + file + "\n")

    def invalidate_items_underneath(self, path):
        update_items = []
        if not socketConnect.nautilusVFSFile_table:
            self.askForOverlay(path)
        else:
            for p, entry in list(socketConnect.nautilusVFSFile_table.items()):
                if p == path or p.startswith(path):
                    update_items.append(entry["item"])
            for item in update_items:
                item.invalidate_extension_info()

    def handle_commands(self, action, args):
        if action == "STATUS":
            state = args[0]
            filename = ":".join(args[1:])
            self.update_file_state(filename, state)
        elif action == "UPDATE_VIEW":
            filename = ":".join(args[0:])
            self.invalidate_items_underneath(filename)
        elif action in ("REGISTER_PATH", "UNREGISTER_PATH"):
            filename = ":".join(args[0:])
            self.invalidate_items_underneath(filename)

    def update_file_state(self, filename, state):
        if filename.endswith("/"):
            filename = filename[:-1]
        update_item = self.find_item_for_file(filename)
        if update_item and update_item["state"] != state:
            update_item["state"] = state
            update_item["item"].invalidate_extension_info()

    def get_columns(self):
        return (
            Nautilus.Column(
                name="NautilusPython::share_state_column",
                attribute="share_state",
                label="Share State",
                description="The ownCloud Share State",
            ),
        )

    def update_file_info(self, item):
        if item.get_uri_scheme() != "file":
            return
        filename = urllib.parse.unquote(item.get_uri()[7:])
        if filename.endswith("/"):
            filename = filename[:-1]

        in_scope = False
        for reg_path in socketConnect.registered_paths:
            if filename == reg_path or filename.startswith(reg_path):
                in_scope = True
                break
        if not in_scope:
            return

        existing = socketConnect.nautilusVFSFile_table.get(filename)
        if existing is None:
            socketConnect.nautilusVFSFile_table[filename] = {"item": item, "state": ""}
            item.add_string_attribute("share_state", "")
            self.askForOverlay(filename)
            return

        # Re-bind the NautilusFileInfo object if Nautilus recreated it,
        # but preserve the cached state so we don't trigger an infinite loop!
        existing["item"] = item
        state = existing["state"]
        if not state:
            self.askForOverlay(filename)
            return

        if state in self.Emblems:
            emblems = self.Emblems[state]
            if emblems:
                for emblem in emblems:
                    item.add_emblem(emblem)
            if "+SWM" in state:
                item.add_string_attribute("share_state", "Shared")
            else:
                item.add_string_attribute("share_state", "")
