"""Addition-time/full-collection contract, isolated fixtures only."""
import unittest
from pathlib import Path
from unittest.mock import patch
from frametrace.storage import LibraryStore
from tests.helpers import video, workspace_temp


class LibraryAdditionContract(unittest.TestCase):
    def test_created_at_survives_edits_and_full_filtered_collection_is_returned(self):
        with workspace_temp('v01013-') as tmp:
            store = LibraryStore(Path(tmp) / 'library.db')
            folders = [store.create_folder(name) for name in ('test01', 'test02', 'test03')]
            with patch('frametrace.storage._now', return_value='2026-01-01T00:00:00+00:00'):
                for i in range(24):
                    store.save(video(f'https://vimeo.com/{10000+i}', title='Target' if i % 2 else 'Other', tags=['keep'] if i % 2 else [], folder_id=folders[0]['id'] if i % 2 else folders[1]['id']))
            initial = store.list()
            self.assertEqual((initial['total'], initial['filtered'], len(initial['items'])), (24, 24, 24))
            first = initial['items'][0]
            with patch('frametrace.storage._now', return_value='2026-10-27T00:00:00+00:00'):
                edited = store.update(first['id'], {'notes': 'edited'})
            self.assertEqual(edited['created_at'], first['created_at'])
            self.assertNotEqual(edited['updated_at'], first['updated_at'])
            filtered = store.list(q='Target', folder=folders[0]['id'], tag='keep', source='vimeo')
            self.assertEqual((filtered['total'], filtered['filtered'], len(filtered['items'])), (24, 12, 12))
            self.assertTrue(all(x['created_at'] == '2026-01-01T00:00:00+00:00' for x in filtered['items']))
            self.assertEqual(store.list()['total'], 24)
            self.assertEqual({f['name'] for f in store.list_folders()['items']}, {'test01', 'test02', 'test03'})

