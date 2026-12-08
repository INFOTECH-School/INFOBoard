from django.test import SimpleTestCase

from collab.models import ExcalidrawRoom
from draw.utils import load_content, prune_deleted_elements, referenced_file_ids

DAY = 24 * 60 * 60 * 1000
NOW = 1_800_000_000_000


def el(id, deleted=False, updated=NOW, **extra):
    return {'id': id, 'isDeleted': deleted, 'updated': updated, 'version': 1, **extra}


class PruneDeletedElementsTests(SimpleTestCase):
    def test_keeps_live_elements_regardless_of_age(self):
        elements = [el('a', updated=NOW - 10 * DAY), el('b')]
        self.assertEqual(prune_deleted_elements(elements, DAY, NOW), elements)

    def test_removes_old_deleted_elements(self):
        elements = [el('a'), el('old', deleted=True, updated=NOW - 2 * DAY)]
        self.assertEqual([e['id'] for e in prune_deleted_elements(elements, DAY, NOW)], ['a'])

    def test_keeps_recently_deleted_elements_as_tombstones(self):
        elements = [el('fresh', deleted=True, updated=NOW - 60_000)]
        self.assertEqual(prune_deleted_elements(elements, DAY, NOW), elements)

    def test_deleted_element_without_timestamp_is_treated_as_old(self):
        elements = [{'id': 'x', 'isDeleted': True}]
        self.assertEqual(prune_deleted_elements(elements, DAY, NOW), [])

    def test_keeps_order(self):
        elements = [el('1'), el('2', deleted=True, updated=0), el('3'), el('4')]
        self.assertEqual([e['id'] for e in prune_deleted_elements(elements, DAY, NOW)], ['1', '3', '4'])


class ReferencedFileIdsTests(SimpleTestCase):
    def test_only_files_of_live_elements(self):
        elements = [
            el('img1', type='image', fileId='f1'),
            el('img2', deleted=True, type='image', fileId='f2'),
            el('line'),
            el('img3', type='image', fileId=None),
        ]
        self.assertEqual(referenced_file_ids(elements), {'f1'})


class RoomElementsSetterTests(SimpleTestCase):
    def test_setter_stores_compressed_bytes(self):
        room = ExcalidrawRoom()
        room.elements = [el('a')]
        self.assertIsInstance(room._elements, bytes)
        self.assertEqual(load_content(room._elements, compressed=True), [el('a')])
