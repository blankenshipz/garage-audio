"""What the source distribution ships, and scripts/install-agent-skill. Synthetic, standard library only.

The installer runs only as a copy in a temporary tree with HOME pointing into that tree.
"""
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = 'skills/garage-audio/SKILL.md'
DESTINATIONS = ('.claude/skills', '.config/opencode/skills')


class Packaging(unittest.TestCase):
    def test_skill_is_shipped_and_required(self):
        self.assertIn('recursive-include skills *', (ROOT / 'MANIFEST.in').read_text().splitlines())
        spec = importlib.util.spec_from_file_location('publication_check', ROOT / 'scripts/publication-check.py')
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        self.assertIn('skills', check.TREES)
        self.assertIn(SKILL, check.REQUIRED)
        self.assertTrue((ROOT / SKILL).is_file())

    def test_openai_agents_is_not_a_dependency(self):
        for name in ('requirements.txt', 'requirements.lock'):
            lines = [re.sub(r'[-_.]+', '-', line.strip().lower()) for line in (ROOT / name).read_text().splitlines()]
            self.assertEqual([line for line in lines if re.match(r'openai(-agents)?\s*==', line)], [], name)

    def test_license_metadata(self):
        project = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
        self.assertEqual(project['license'], 'MIT')
        self.assertEqual(project['license-files'], ['LICENSE'])
        self.assertEqual([name for name in project['classifiers'] if name.startswith('License ::')], [])


class InstallAgentSkill(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.repo, self.home = base / 'repo', base / 'home'
        self.home.mkdir()
        (self.repo / 'scripts').mkdir(parents=True)
        shutil.copy2(ROOT / 'scripts/install-agent-skill', self.repo / 'scripts')

    def add_skill(self, name='garage-audio'):
        skill = self.repo / 'skills' / name
        skill.mkdir(parents=True)
        (skill / 'SKILL.md').write_text('---\nname: test\n---\n')
        return skill

    def targets(self):
        for name in DESTINATIONS:
            (self.home / name).mkdir(parents=True)
        return [self.home / name / 'garage-audio' for name in DESTINATIONS]

    def install(self, home=None):
        env = {'PATH': os.environ['PATH'], 'HOME': str(self.home) if home is None else home}
        return subprocess.run(['sh', str(self.repo / 'scripts/install-agent-skill')], env=env, cwd=self.repo,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)

    def refused(self, message, **options):
        done = self.install(**options)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn(message, done.stderr)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_missing_or_empty_skills_creates_nothing(self):
        self.refused(SKILL)
        (self.repo / 'skills').mkdir()
        self.refused(SKILL)
        (self.repo / 'skills/garage-audio').mkdir()
        self.refused(SKILL)

    def test_unusable_home_is_refused(self):
        self.add_skill()
        self.refused('HOME is not set', home='')
        self.refused('HOME is not an absolute path', home='relative')
        self.assertFalse((self.repo / 'relative').exists())
        missing = self.home.parent / 'missing'
        self.refused('HOME is not an existing directory', home=str(missing))
        self.assertFalse(missing.exists())

    def test_links_every_skill_and_can_run_again(self):
        skill = self.add_skill()
        (self.repo / 'skills/draft').mkdir()
        for _ in range(2):
            done = self.install()
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn('draft: no SKILL.md', done.stderr)
            for name in DESTINATIONS:
                self.assertEqual([path.name for path in (self.home / name).iterdir()], ['garage-audio'])
                self.assertEqual(os.readlink(self.home / name / 'garage-audio'), str(skill))
        self.assertEqual([path.name for path in skill.iterdir()], ['SKILL.md'])

    def test_blocked_destination_is_reported_and_the_other_is_linked(self):
        self.add_skill()
        (self.home / '.claude').mkdir()
        (self.home / '.claude/skills').write_text('mine')
        done = self.install()
        self.assertEqual(done.returncode, 1)
        self.assertIn('exists and is not a directory', done.stderr)
        self.assertEqual((self.home / '.claude/skills').read_text(), 'mine')
        self.assertTrue((self.home / DESTINATIONS[1] / 'garage-audio').is_symlink())

    def test_real_directory_at_one_target_is_kept_and_reported(self):
        skill = self.add_skill()
        targets = self.targets()
        targets[0].mkdir()
        done = self.install()
        self.assertEqual(done.returncode, 1)
        self.assertIn(f'{targets[0]}: exists and is not a symlink', done.stderr)
        self.assertNotIn('nothing was linked', done.stderr)
        self.assertFalse(targets[0].is_symlink())
        self.assertEqual(list(targets[0].iterdir()), [])
        self.assertEqual(os.readlink(targets[1]), str(skill))

    def test_links_to_something_else_are_kept_and_reported(self):
        self.add_skill()
        mine = self.home / 'mine/skills/garage-audio'
        mine.mkdir(parents=True)
        (mine / 'SKILL.md').write_text('mine')
        targets = self.targets()
        targets[0].symlink_to(mine)
        targets[1].symlink_to('/nonexistent/somewhere-else')
        done = self.install()
        self.assertEqual(done.returncode, 1)
        self.assertIn('nothing was linked', done.stderr)
        for target, kept in zip(targets, (str(mine), '/nonexistent/somewhere-else')):
            self.assertIn(f'{target}: is a symlink to something else ({kept})', done.stderr)
            self.assertEqual(os.readlink(target), kept)
        self.assertEqual([path.name for path in mine.iterdir()], ['SKILL.md'])

    def test_dangling_link_of_a_moved_checkout_is_relinked(self):
        skill = self.add_skill()
        targets = self.targets()
        targets[0].symlink_to('/nonexistent/old-checkout/skills/garage-audio')
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        for target in targets:
            self.assertEqual(os.readlink(target), str(skill))


if __name__ == '__main__':
    unittest.main()
