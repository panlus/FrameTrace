"""v0.6 HTTP integration regressions using only disposable local databases."""
from pathlib import Path
import unittest
from urllib.parse import quote

from tests.helpers import video, workspace_temp
from tests.smoke_v06 import serving, request, library_state, load_static_assets


class V06IntegrationTests(unittest.TestCase):
    def test_preview_assets_leave_empty_library_counts_and_catalog_empty(self):
        with workspace_temp('v06-preview-') as directory, serving(Path(directory)) as server:
            before = library_state(server)
            self.assertEqual(before['library']['total'], 0)
            self.assertEqual(before['tags'], {'tags': []})
            self.assertGreaterEqual(load_static_assets(server), 13)
            self.assertEqual(library_state(server), before)
            result = request(server, 'GET', '/api/library?q=' + quote('城市光影'))
            self.assertEqual((result['total'], result['filtered']), (0, 0))
            discover = request(server, 'GET', '/api/discover?source=bilibili&q=' + quote('城市光影'), expected=400)
            self.assertEqual(discover['error']['code'], 'invalid_input')
            self.assertNotIn('external_url', discover)
            self.assertEqual(library_state(server), before)

    def test_folder_move_preserves_content_and_actual_counts_after_reopen(self):
        with workspace_temp('v06-move-') as directory:
            data = Path(directory)
            with serving(data) as server:
                purple = request(server, 'POST', '/api/folders', {'name': 'Purple', 'color': 'purple', 'icon': 'layers'}, 201)['folder']
                blue = request(server, 'POST', '/api/folders', {'name': 'Blue', 'color': 'blue', 'icon': 'film'}, 201)['folder']
                item = request(server, 'POST', '/api/library', video(folder_id=purple['id'], notes='keep', tags=['Keep']), 201)['item']
                endpoint = f"/api/library/{item['id']}"
                changed = request(server, 'PATCH', endpoint, {'folder_id': blue['id']})['item']
                self.assertEqual((changed['notes'], changed['tags']), ('keep', ['Keep']))
                folders = request(server, 'GET', '/api/folders')
                self.assertEqual({f['id']: f['count'] for f in folders['items']}, {purple['id']: 0, blue['id']: 1})
                self.assertEqual(folders['unclassified'], 0)
                expected = library_state(server)
            with serving(data) as server:
                self.assertEqual(library_state(server), expected)
                self.assertEqual(request(server, 'GET', endpoint)['item']['folder_id'], blue['id'])

    def test_failed_folder_move_does_not_change_assignment_or_catalog(self):
        with workspace_temp('v06-reject-') as directory, serving(Path(directory)) as server:
            item = request(server, 'POST', '/api/library', video(notes='keep', tags=['Keep']), 201)['item']
            before = library_state(server)
            request(server, 'PATCH', f"/api/library/{item['id']}", {'folder_id': 999999}, 400)
            self.assertEqual(library_state(server), before)


if __name__ == '__main__':
    unittest.main()
