"""Checks of local tool selection and the sampler's input boundary."""

import os
from pathlib import Path, PureWindowsPath
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import media_guard
import media_sampler
import qa_io
from qa_io import QAError, scoped_path


class MediaBoundaryTests(unittest.TestCase):
    def test_short_alias_matching_uses_only_the_authorized_root(self):
        root = PureWindowsPath("C:" + "/Full Directory/Original Media")
        alias = PureWindowsPath("C:" + "/FULLDI~1/ORIGIN~1")
        mixed = alias.parent / root.name / "clip.mp4"
        with patch.object(qa_io, "windows_short_path", return_value=alias) as short_path:
            self.assertTrue(qa_io.within_lexical_root(mixed, root))
            short_path.assert_called_once_with(root)
            self.assertFalse(qa_io.within_lexical_root(alias.parent, root))
            self.assertFalse(qa_io.within_lexical_root(alias.parent / "ORIGIN~2/clip.mp4", root))

    def test_tool_lookup_uses_absolute_path_entries_only(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / ('sample-tool.exe' if os.name == 'nt' else 'sample-tool')
            executable.write_bytes(b'lookup fixture; never run')
            executable.chmod(0o700)
            with patch.object(media_guard.os, 'get_exec_path', return_value=['.', 'relative']):
                self.assertIsNone(media_guard.find_media_tool('sample-tool'))
            with patch.object(media_guard.os, 'get_exec_path', return_value=['.', directory]):
                self.assertEqual(str(executable), media_guard.find_media_tool('sample-tool'))

    def test_review_input_requires_a_regular_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with self.assertRaisesRegex(QAError, '普通文件'):
                scoped_path(root, root, [root])

    def test_sampler_rejects_an_unlisted_single_image_format(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'project'
            project.mkdir()
            source = project / 'still.png'
            Image.new('RGB', (8, 8), '#020304').save(source)
            with self.assertRaisesRegex(QAError, '(?i)whitelist'):
                media_sampler.sample(project, source, root / 'frames', 'fixture', [0])
            self.assertFalse((root / 'frames').exists())

    def test_media_command_timeout_is_reported_as_incomplete(self):
        with patch.object(media_sampler.subprocess, 'run', side_effect=subprocess.TimeoutExpired('ffprobe', 60)):
            with self.assertRaisesRegex(QAError, '超时'):
                media_sampler.run_media(['ffprobe', '-version'])
