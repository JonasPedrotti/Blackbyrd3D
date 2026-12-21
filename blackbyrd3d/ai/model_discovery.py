"""Background model discovery shared by Assistant setup and Settings."""

import threading

from PySide6.QtCore import QObject, Signal

from ..utils.ui_thread import poster


class ModelDiscovery(QObject):
    finished = Signal(str, object, str)

    def start(self, endpoint: str):
        post = poster(self)

        def fetch():
            from .local_client import discover_models
            try:
                models, error = discover_models(endpoint), ""
            except Exception as exc:
                models, error = [], str(exc)
            post(lambda own: own.finished.emit(endpoint, models, error))
        threading.Thread(target=fetch, daemon=True).start()
