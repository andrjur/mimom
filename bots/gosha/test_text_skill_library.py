import json
from pathlib import Path
import tempfile
import unittest
import sync_skill_library as syncer
import text_skill_library as library


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.source=self.root/'sources'/'offer-copywriting';self.source.mkdir(parents=True)
        (self.source/'SKILL.md').write_text('---\nname: offer-copywriting\ndescription: Офферы и тексты услуг\n---\n'
            'Пиши конкретно. [Справка](references/example.md) [Script](scripts/run.py) [Escape](../secret.md)',encoding='utf-8')
        (self.source/'references').mkdir();(self.source/'references'/'example.md').write_text('Полезный пример оффера.',encoding='utf-8')
        (self.source/'scripts').mkdir();(self.source/'scripts'/'run.py').write_text('DO_NOT_SEND_OR_EXECUTE',encoding='utf-8')
        (self.source.parent/'secret.md').write_text('PRIVATE_OUTSIDE_SKILL',encoding='utf-8')
        self.catalog=self.root/'catalog'
        self.catalog.mkdir()
        self.data=syncer.sync(self.catalog,[self.source.parent])

    def tearDown(self):self.tmp.cleanup()

    def test_library_contains_full_assets_and_preserves_local_changes(self):
        skill=self.data['skills'][0];entry=self.catalog/skill['entry']
        self.assertTrue((entry.parent/'scripts'/'run.py').is_file())
        entry.write_text('LOCAL EDIT',encoding='utf-8')
        self.source.joinpath('SKILL.md').write_text('SOURCE UPDATE',encoding='utf-8')
        newer=syncer.sync(self.catalog,[self.source.parent])
        self.assertEqual(entry.read_text(encoding='utf-8'),'LOCAL EDIT')
        self.assertIn(str(entry),newer['conflicts_preserved'])

    def test_relevant_skill_and_reference_but_not_script_or_escape_are_sent(self):
        text,selected=library.bundle({},'Напиши оффер для услуги',self.catalog)
        self.assertEqual(len(selected),1)
        self.assertIn('Пиши конкретно',text);self.assertIn('Полезный пример',text)
        self.assertNotIn('DO_NOT_SEND_OR_EXECUTE',text);self.assertNotIn('PRIVATE_OUTSIDE_SKILL',text)
        self.assertEqual(library.bundle({},'Привет',self.catalog),('',[]))

    def test_preferences_are_personal_and_off_is_respected(self):
        one={};two={}
        library.command(one,'/skills off',self.catalog)
        self.assertEqual(library.bundle(one,'Напиши оффер',self.catalog),('',[]))
        self.assertTrue(library.bundle(two,'Напиши оффер',self.catalog)[0])
        library.command(one,'/skills use offer-copywriting',self.catalog)
        self.assertTrue(library.bundle(one,'Привет',self.catalog)[0])
        self.assertNotIn('text_skills',two)

    def test_explicit_matching_is_not_a_substring(self):
        self.assertTrue(library.select({},'$offer-copywriting помоги',self.catalog))
        self.assertFalse(library.select({},'$offer-copywriting-other помоги',self.catalog))

    def test_invalid_choice_does_not_change_preferences(self):
        account={'text_skills':'off'}
        with self.assertRaises(ValueError):library.command(account,'/skills use missing',self.catalog)
        self.assertEqual(account['text_skills'],'off')

    def test_actual_library_has_all_entries_readable(self):
        skills=library.load()
        self.assertGreaterEqual(len(skills),110)
        for skill in skills:
            self.assertTrue((library.CATALOG/skill['entry']).is_file(),skill['id'])


if __name__=='__main__':unittest.main()
