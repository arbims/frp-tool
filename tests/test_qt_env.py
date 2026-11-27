import os
import unittest
from unittest.mock import patch

from qt_env import prepare_gui_environment


class PrepareGuiEnvironmentTests(unittest.TestCase):
    def test_windows_ignores_wsl_environment_and_proc_version(self):
        environment = {"WSL_DISTRO_NAME": "Ubuntu", "WAYLAND_DISPLAY": "wayland-0"}
        with patch.dict(os.environ, environment, clear=True), \
                patch("qt_env.sys.platform", "win32"), \
                patch("qt_env.Path") as path:
            prepare_gui_environment()
            self.assertNotIn("QT_QPA_PLATFORM", os.environ)
            self.assertNotIn("DISPLAY", os.environ)
            self.assertEqual(os.environ["WAYLAND_DISPLAY"], "wayland-0")
            path.assert_not_called()

    def test_wsl_uses_xcb(self):
        environment = {"WSL_DISTRO_NAME": "Ubuntu", "WAYLAND_DISPLAY": "wayland-0"}
        with patch.dict(os.environ, environment, clear=True), \
                patch("qt_env.sys.platform", "linux"), \
                patch("qt_env.Path") as path:
            path.return_value.read_text.return_value = "Linux"
            prepare_gui_environment()
            self.assertEqual(os.environ["QT_QPA_PLATFORM"], "xcb")
            self.assertEqual(os.environ["DISPLAY"], ":0")
            self.assertNotIn("WAYLAND_DISPLAY", os.environ)

    def test_linux_wsl_detected_from_proc_version(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch("qt_env.sys.platform", "linux"), \
                patch("qt_env.Path") as path:
            path.return_value.read_text.return_value = "Linux Microsoft WSL2"
            prepare_gui_environment()
            self.assertEqual(os.environ["QT_QPA_PLATFORM"], "xcb")

    def test_native_linux_does_not_force_a_platform(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch("qt_env.sys.platform", "linux"), \
                patch("qt_env.Path") as path:
            path.return_value.read_text.return_value = "Linux"
            prepare_gui_environment()
            self.assertNotIn("QT_QPA_PLATFORM", os.environ)

    def test_explicit_platform_is_preserved(self):
        environment = {"QT_QPA_PLATFORM": "offscreen", "WSL_DISTRO_NAME": "Ubuntu"}
        with patch.dict(os.environ, environment, clear=True), \
                patch("qt_env.sys.platform", "linux"):
            prepare_gui_environment()
            self.assertEqual(os.environ["QT_QPA_PLATFORM"], "offscreen")


if __name__ == "__main__":
    unittest.main()
