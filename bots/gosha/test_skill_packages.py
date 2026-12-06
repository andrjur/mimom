from pathlib import Path
import tempfile
import unittest
from skill_packages import install, requested


class PackageTests(unittest.TestCase):
    def test_only_explicit_skill_request(self):
        self.assertTrue(requested('Добавь навык продвижение в пинтерест'))
        self.assertFalse(requested('Расскажи, какие навыки есть'))

    def test_install_is_repeatable_but_never_overwrites_existing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / 'out/skills/pinterest-promotion'
            package.mkdir(parents=True)
            file = package / 'SKILL.md'
            file.write_text('---\nname: pinterest-promotion\ndescription: Pinterest workflow\n---\nGrounded source.', encoding='utf-8')
            installed = install(root / 'out', root / 'skills')
            self.assertEqual(install(root / 'out', root / 'skills'), installed)
            file.write_text(file.read_text(encoding='utf-8') + ' changed', encoding='utf-8')
            with self.assertRaises(ValueError): install(root / 'out', root / 'skills')

    def test_bad_name_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / 'out/skills/valid-name'
            package.mkdir(parents=True)
            (package / 'SKILL.md').write_text('---\nname: different-name\ndescription: test\n---\n', encoding='utf-8')
            with self.assertRaises(ValueError): install(root / 'out', root / 'installed')


if __name__ == '__main__': unittest.main()
