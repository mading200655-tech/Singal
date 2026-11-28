"""Signal add-on entry point loaded by CrossBorder Desk."""

from __future__ import annotations

from typing import TYPE_CHECKING

from signal_view import SignalLoginView

if TYPE_CHECKING:
    import tkinter as tk

    from login_instances import LoginInstance
    from workspace import Workspace


class Addon:
    id = "signal"
    platform = "Signal"
    version = "1.0.0"

    def __init__(self, workspace: Workspace):
        self.ws = workspace

    def open(self) -> None:
        self.ws.web_page.open_addon_instance(self)
        self.ws.navigate("web")

    def create_view(
        self, master: tk.Misc, workspace: Workspace, instance: LoginInstance
    ) -> tk.Frame:
        return SignalLoginView(master, workspace, instance)
