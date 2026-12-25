import base64
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from PIL import Image
from Department.视觉设计部.xiaoha.features import seedream_layer_canvas as canvas


class SeedreamLayerCanvasTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.layers = []
        for index, (size, color, box) in enumerate([
            ((100, 80), 'white', None),
            ((30, 20), (255, 0, 0, 255), {'absolute': [10, 20, 40, 40]}),
            ((20, 20), (0, 0, 255, 128), {'normalized': [200, 250, 400, 500]}),
        ]):
            path = self.folder / f'{index}.png'
            Image.new('RGBA', size, color).save(path)
            self.layers.append({'z_index': index, 'source': str(path), 'bounding_box': box, 'name': f'图层 {index}'})
        self.initial = canvas.initial_document(self.layers)

    def test_reconstructs_original_geometry_order_and_alpha(self):
        document = canvas.initial_document(list(reversed(self.layers)))
        self.assertEqual(document, self.initial)
        self.assertEqual(document['layers'][2], {'id': 'layer-2', 'x': 20, 'y': 20, 'width': 20, 'height': 20, 'visible': True, 'locked': False})
        self.assertTrue(document['layers'][0]['locked'])
        image = canvas.compose_document(self.layers, document)
        self.assertEqual(image.size, (100, 80))
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255, 255))
        self.assertEqual(image.getpixel((15, 25)), (255, 0, 0, 255))
        self.assertEqual(image.getpixel((25, 25)), (127, 0, 128, 255))

    def test_move_resize_reorder_visibility_and_saved_reload(self):
        document = copy.deepcopy(self.initial)
        red = document['layers'].pop(1)
        red.update(x=25, y=15, width=45, height=30)
        document['layers'].append(red)
        canvas.save_document(self.folder, document)
        restored = canvas.load_document(self.folder, self.initial)
        self.assertEqual(restored, document)
        image = canvas.compose_document(self.layers, restored)
        self.assertEqual(image.getpixel((30, 30)), (255, 0, 0, 255))
        self.assertEqual(image.getpixel((65, 40)), (255, 0, 0, 255))
        self.assertEqual(image.getpixel((15, 25)), (255, 255, 255, 255))
        restored['layers'][-1]['visible'] = False
        self.assertEqual(canvas.compose_document(self.layers, restored).getpixel((30, 30)), (127, 127, 255, 255))
        self.assertEqual(canvas.load_document(self.folder, self.initial)['layers'][-1]['visible'], True)

    def test_export_element_uses_edited_size_original_alpha_and_no_surrounding_pixels(self):
        document = copy.deepcopy(self.initial)
        document["layers"][2].update(width=40, height=40, x=-20, visible=False)
        result = canvas.element_png(self.layers, document, "layer-2")
        self.assertEqual(result["name"], "图层 2")
        with Image.open(io.BytesIO(base64.b64decode(result["url"].split(",")[1]))) as image:
            self.assertEqual(image.size, (40, 40))
            self.assertEqual(image.getpixel((0, 0)), (0, 0, 255, 128))
        with self.assertRaises(ValueError):
            canvas.element_png(self.layers, document, "unrelated")

    def test_export_matches_saved_layout_without_overwriting_originals(self):
        originals = [Path(layer['source']).read_bytes() for layer in self.layers]
        document = copy.deepcopy(self.initial)
        document['layers'][1]['x'] = -15
        document['layers'][2]['visible'] = False
        with zipfile.ZipFile(io.BytesIO(canvas.export_archive(self.layers, document))) as archive:
            layout = json.loads(archive.read('canvas-layout.json'))
            self.assertEqual(layout['layers'], document['layers'])
            self.assertEqual([asset['id'] for asset in layout['assets']], ['layer-0', 'layer-1', 'layer-2'])
            self.assertEqual(archive.read('layers/01.png'), originals[1])
            with Image.open(io.BytesIO(archive.read('edited.png'))) as image:
                self.assertEqual(image.getpixel((0, 25)), (255, 0, 0, 255))
                self.assertEqual(image.getpixel((30, 25)), (255, 255, 255, 255))
        self.assertEqual([Path(layer['source']).read_bytes() for layer in self.layers], originals)

    def test_rejects_foreign_layers_bad_geometry_and_canvas_size(self):
        mutations = [
            lambda doc: doc['layers'][1].update(id='../other-task/image.png'),
            lambda doc: doc['layers'][1].update(id='layer-0'),
            lambda doc: doc['layers'][1].update(width=float('nan')),
            lambda doc: doc['layers'][1].update(height=float('inf')),
            lambda doc: doc['layers'][1].update(x=32001),
            lambda doc: doc['layers'][1].update(width=0),
            lambda doc: doc['layers'][1].update(width=16000, height=16000),
            lambda doc: doc['layers'][1].update(visible='yes'),
            lambda doc: doc.update(width=200),
            lambda doc: doc['layers'].pop(),
        ]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                document = copy.deepcopy(self.initial)
                mutate(document)
                with self.assertRaises(ValueError):
                    canvas.validate_document(document, self.initial['layers'], (100, 80))

    def test_reset_and_separate_task_documents_are_independent(self):
        edited = copy.deepcopy(self.initial)
        edited['layers'][1]['x'] = 50
        canvas.save_document(self.folder, edited)
        second = self.folder / 'other-task'
        second.mkdir()
        self.assertEqual(canvas.load_document(second, self.initial), self.initial)
        canvas.save_document(self.folder, self.initial)
        self.assertEqual(canvas.load_document(self.folder, self.initial), self.initial)
        self.assertFalse(list(self.folder.glob('*.tmp')))


if __name__ == '__main__':
    unittest.main()
