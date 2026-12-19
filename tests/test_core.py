import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('pack_core', ROOT / 'objmc_blender/core.py')
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)


class PackTests(unittest.TestCase):
    def test_project_visibility_and_item_command_after_armor_revert(self):
        for target in ('26.3', '1.21.11'):
            for project in ('FIRST_PERSON', 'THIRD_PERSON'):
                for old_toggle in (False, True):
                    with self.subTest(target=target, project=project, old_toggle=old_toggle):
                        selector = core.context_item_definition(
                            'demo', 'sword', target, project, old_toggle)['model']
                        def resolve(context):
                            return next((case['model'] for case in selector['cases']
                                         if context in case['when']), selector['fallback'])
                        for context in ('firstperson_righthand', 'firstperson_lefthand'):
                            self.assertEqual(resolve(context)['type'] == 'minecraft:empty',
                                             project == 'THIRD_PERSON')
                        for context in ('thirdperson_righthand', 'thirdperson_lefthand', 'head'):
                            self.assertEqual(resolve(context)['type'] == 'minecraft:empty',
                                             project == 'FIRST_PERSON')
                        for context in ('gui', 'ground', 'fixed', 'on_shelf'):
                            self.assertEqual(resolve(context)['type'], 'minecraft:model')
                            self.assertEqual(resolve(context)['tints'],
                                             [{'type': 'minecraft:custom_model_data',
                                              'index': 0, 'default': 0}])

    def test_give_command_uses_default_and_custom_base_items(self):
        self.assertEqual(core.give_command('demo', 'sword'),
                         '/give @s minecraft:stick[minecraft:item_model="demo:sword",'
                         'minecraft:custom_model_data={colors:[0]}]')
        self.assertEqual(core.give_command('demo', 'player/idle', base_item='blaze_rod', autoplay=False),
                         '/give @s minecraft:blaze_rod[minecraft:item_model="demo:player/idle",'
                         'minecraft:custom_model_data={colors:[8388608]}]')
        self.assertEqual(core.give_command('demo', 'sword', autoplay=False, color=0xFF8040),
                         '/give @s minecraft:stick[minecraft:item_model="demo:sword",'
                         'minecraft:custom_model_data={colors:[16744512]}]')

    def test_resource_paths_reject_escape_and_invalid_names(self):
        for namespace, name in [('A', 'thing'), ('demo', '../bad'), ('demo', '/bad'),
                                ('demo', 'a//b'), ('demo', 'a\\b'), ('demo', 'a.b/..')]:
            with self.subTest(namespace=namespace, name=name), self.assertRaises(ValueError):
                core.validate_resource(namespace, name)
        core.validate_resource('demo_pack', 'weapons/sword')

    def test_item_uses_custom_model_data_tint_and_namespaced_model(self):
        result = core.item_definition('demo', 'sword')
        self.assertEqual(result['model']['model'], 'demo:item/sword')
        self.assertEqual(result['model']['tints'], [{'type': 'minecraft:custom_model_data',
                                              'index': 0, 'default': 0}])

    def test_item_uses_fixed_tint_fallback_in_every_visible_context(self):
        for target in ('26.3', '1.21.11'):
            selector = core.context_item_definition(
                'demo', 'sword', target, 'FIRST_PERSON')['model']
            models = [selector['fallback'], *(case['model'] for case in selector['cases'])]
            for model in models:
                if model['type'] == 'minecraft:model':
                    self.assertEqual(model['tints'],
                                     [{'type': 'minecraft:custom_model_data',
                                      'index': 0, 'default': 0}])

    def test_resource_build_failure_preserves_existing_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'pack'
            dest.mkdir()
            (dest / 'pack.mcmeta').write_text('{"pack": {"pack_format": 75}}')
            (dest / 'keep.txt').write_text('original')
            def fail(stage):
                (stage / 'partial').write_text('bad')
                raise ValueError('conversion failed')
            with self.assertRaises(ValueError):
                core.publish_resources(dest, ['assets/demo/model.json', 'assets/demo/texture.png'], fail)
            self.assertEqual((dest / 'keep.txt').read_text(), 'original')
            self.assertEqual(list(Path(tmp).iterdir()), [dest])

    def test_publish_resources_updates_only_requested_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'pack'
            dest.mkdir()
            (dest / 'pack.mcmeta').write_text('{"pack": {"pack_format": 75}}')
            (dest / 'old').write_text('old')
            (dest / 'model.json').write_text('previous')
            def build(stage):
                (stage / 'model.json').write_text('new')
                (stage / 'texture.png').write_bytes(b'png')
            core.publish_resources(dest, ['model.json', 'texture.png'], build)
            self.assertEqual((dest / 'old').read_text(), 'old')
            self.assertEqual((dest / 'model.json').read_text(), 'new')
            self.assertEqual((dest / 'texture.png').read_bytes(), b'png')

    def test_second_file_failure_rolls_back_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            (dest / 'pack.mcmeta').write_text('{"pack": {}}')
            (dest / 'model.json').write_text('old model')
            (dest / 'texture.png').write_bytes(b'old png')
            def build(stage):
                (stage / 'model.json').write_text('new')
                (stage / 'texture.png').write_bytes(b'new png')
            real_replace = core.os.replace
            def fail_second(src, dst):
                if Path(src).name == 'texture.png' and Path(src).parent.name != '.backups':
                    raise OSError('simulated write failure')
                return real_replace(src, dst)
            with patch.object(core.os, 'replace', side_effect=fail_second), self.assertRaises(OSError):
                core.publish_resources(dest, ['model.json', 'texture.png'], build)
            self.assertEqual((dest / 'model.json').read_text(), 'old model')
            self.assertEqual((dest / 'texture.png').read_bytes(), b'old png')

    def test_resources_require_pack_root_and_cannot_escape_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            with self.assertRaisesRegex(ValueError, 'pack.mcmeta'):
                core.publish_resources(dest, ['model.json'], lambda p: None)
            (dest / 'pack.mcmeta').write_text('{"pack": {}}')
            with self.assertRaises(ValueError):
                core.publish_resources(dest, ['../escape.json'], lambda p: None)

    def test_26_3_model_replaces_removed_shade_field(self):
        model = {'elements': [{'shade': False}, {'shade': True}, {'from': [0,0,0]}]}
        core.adapt_model_26_3(model)
        self.assertEqual(model['elements'][0], {'shade_direction_override': 'up'})
        self.assertNotIn('shade', model['elements'][1])
        self.assertNotIn('shade_direction_override', model['elements'][1])

    def test_metadata_and_command_target_selected_resource(self):
        self.assertEqual(core.pack_metadata(75, 'Test')['pack']['min_format'], 75)
        self.assertIn('minecraft:item_model="demo:sword"', core.give_command('demo', 'sword'))


if __name__ == '__main__':
    unittest.main()
