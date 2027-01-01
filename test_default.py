import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


def _load_default_module(files=None):
    files = {} if files is None else files

    xbmc = types.ModuleType("xbmc")
    xbmc.LOGDEBUG = 0
    xbmc.LOGWARNING = 3
    xbmc.LOGERROR = 4
    xbmc.logs = []
    xbmc.log = lambda msg, level=0: xbmc.logs.append((level, msg))
    xbmc.executeJSONRPC = MagicMock(return_value=json.dumps({}))

    class Monitor:
        def __init__(self):
            pass

        def abortRequested(self):
            return True

        def waitForAbort(self, _timeout):
            return True

    xbmc.Monitor = Monitor

    xbmcaddon = types.ModuleType("xbmcaddon")
    addon = MagicMock()
    addon.getAddonInfo.side_effect = lambda key: {
        "id": "service.nfo.updater",
        "name": "Watchedstate NFO Updater",
        "version": "1.2.1+matrix",
    }[key]
    xbmcaddon.Addon = MagicMock(return_value=addon)

    xbmcvfs = types.ModuleType("xbmcvfs")
    xbmcvfs.write_succeeds = True
    xbmcvfs.exists = lambda path: path in files

    class VfsFile:
        def __init__(self, path, mode="r"):
            self.path = path
            self.mode = mode

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return files[self.path]

        def write(self, data):
            if not xbmcvfs.write_succeeds:
                return False
            files[self.path] = data
            return True

    xbmcvfs.File = VfsFile

    xbmcgui = types.ModuleType("xbmcgui")
    xbmcgui.NOTIFICATION_ERROR = "error"
    xbmcgui.Dialog = MagicMock()

    mocks = {
        "xbmc": xbmc,
        "xbmcaddon": xbmcaddon,
        "xbmcvfs": xbmcvfs,
        "xbmcgui": xbmcgui,
    }
    spec = importlib.util.spec_from_file_location(
        "nfo_updater_default",
        Path(__file__).resolve().parent / "default.py",
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, mocks):
        spec.loader.exec_module(module)
    return module, xbmc, xbmcvfs, xbmcgui


class TestNFOUpdater(unittest.TestCase):
    def test_updates_webm_mkv_mp4_with_xml_declaration(self):
        xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<movie><title>Clip</title></movie>'
        for ext in (".webm", ".mkv", ".mp4"):
            with self.subTest(ext=ext):
                video = f"/media/clip{ext}"
                nfo = "/media/clip.nfo"
                files = {nfo: xml}
                mod, _xbmc, _xbmcvfs, _xbmcgui = _load_default_module(files)
                ok = mod.NFOUpdater.update_nfo({"file": video}, 1, "movie", "movie")
                self.assertTrue(ok)
                self.assertIn("<watched>true</watched>", files[nfo])
                self.assertIn("<playcount>1</playcount>", files[nfo])
                self.assertIn("<lastplayed>", files[nfo])

    def test_updates_nfo_without_xml_declaration(self):
        files = {
            "/media/video.nfo": "<movie><title>No Header</title><watched>false</watched></movie>",
        }
        mod, _xbmc, _xbmcvfs, _xbmcgui = _load_default_module(files)
        ok = mod.NFOUpdater.update_nfo({"file": "/media/video.webm"}, 1, "movie", "movie")
        self.assertTrue(ok)
        self.assertIn("<watched>true</watched>", files["/media/video.nfo"])
        self.assertIn("<playcount>1</playcount>", files["/media/video.nfo"])

    def test_updates_nfo_with_utf8_bom_and_xml_declaration(self):
        files = {
            "/media/bom.nfo": '\ufeff<?xml version="1.0" encoding="UTF-8"?>\n<movie><title>BOM</title></movie>',
        }
        mod, _xbmc, _xbmcvfs, _xbmcgui = _load_default_module(files)
        ok = mod.NFOUpdater.update_nfo({"file": "/media/bom.mkv"}, 1, "movie", "movie")
        self.assertTrue(ok)
        self.assertIn("<watched>true</watched>", files["/media/bom.nfo"])
        self.assertIn("<playcount>1</playcount>", files["/media/bom.nfo"])

    def test_updates_multiepisode_nfo_without_xml_declaration(self):
        files = {
            "/media/ep12.nfo": (
                "<episodedetails><episode>1</episode><title>One</title></episodedetails>\n"
                "<episodedetails><episode>2</episode><title>Two</title></episodedetails>"
            ),
        }
        mod, _xbmc, _xbmcvfs, _xbmcgui = _load_default_module(files)
        ok = mod.NFOUpdater.update_nfo(
            {"file": "/media/ep12.mkv", "episode": 2}, 1, "episode", "episodedetails"
        )
        self.assertTrue(ok)
        self.assertNotIn("<episode>1</episode>\n\t<title>One</title>\n\t<watched>", files["/media/ep12.nfo"])
        self.assertIn("<playcount>1</playcount>", files["/media/ep12.nfo"])

    def test_missing_nfo_returns_false_without_raising(self):
        mod, xbmc, _xbmcvfs, _xbmcgui = _load_default_module({})
        ok = mod.NFOUpdater.update_nfo({"file": "/media/missing.mkv"}, 1, "movie", "movie")
        self.assertFalse(ok)
        self.assertTrue(any("Error processing NFO" in msg for _lvl, msg in xbmc.logs))

    def test_parse_error_logs_exception_message(self):
        files = {"/media/bad.nfo": "<movie><title>Unclosed</movie>"}
        mod, xbmc, _xbmcvfs, _xbmcgui = _load_default_module(files)
        ok = mod.NFOUpdater.update_nfo({"file": "/media/bad.webm"}, 1, "movie", "movie")
        self.assertFalse(ok)
        self.assertTrue(
            any(lvl == xbmc.LOGERROR and "Error processing NFO:" in msg for lvl, msg in xbmc.logs)
        )

    def test_permission_error_logs_exception_message(self):
        files = {
            "/media/ro.nfo": '<?xml version="1.0" encoding="UTF-8"?>\n<movie><title>RO</title></movie>',
        }
        mod, xbmc, xbmcvfs, xbmcgui = _load_default_module(files)
        xbmcvfs.write_succeeds = False
        ok = mod.NFOUpdater.update_nfo({"file": "/media/ro.mkv"}, 1, "movie", "movie")
        self.assertFalse(ok)
        xbmcgui.Dialog.return_value.notification.assert_called_once()
        self.assertTrue(
            any(
                lvl == xbmc.LOGERROR and "NFO update/creation failed." in msg
                for lvl, msg in xbmc.logs
            )
        )

    def test_videolibrary_onupdate_handles_mkv_movie(self):
        files = {
            "/media/movie.nfo": "<movie><title>Film</title></movie>",
        }
        mod, xbmc, _xbmcvfs, _xbmcgui = _load_default_module(files)
        xbmc.executeJSONRPC.return_value = json.dumps(
            {"result": {"moviedetails": {"file": "/media/movie.mkv"}}}
        )
        updater = mod.NFOUpdater()
        updater.onNotification(
            "xbmc",
            "VideoLibrary.OnUpdate",
            json.dumps({"item": {"type": "movie", "id": 7}, "playcount": 0}),
        )
        self.assertIn("<watched>false</watched>", files["/media/movie.nfo"])
        self.assertIn("<playcount>0</playcount>", files["/media/movie.nfo"])


if __name__ == "__main__":
    unittest.main()
