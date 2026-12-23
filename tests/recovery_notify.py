"""Recovery notification hook. Placeholder: Wave 5A Chunk A3 adds the notifier and its tests.

Standard library only: no Docker, root, network or real hardware."""
import unittest

from garage_audio import host_config


class NotifyHookDefault(unittest.TestCase):
    def test_no_hook_unless_configured(self):
        self.assertIsNone(host_config.notify_hook({}))


if __name__ == '__main__':
    unittest.main()
