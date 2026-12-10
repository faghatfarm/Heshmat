import json
import tempfile
import unittest
from pathlib import Path

import fitz

from backend import HeshmatBackend


class BackendIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.shared = root / 'heshbil'
        self.own = root / 'heshmat'
        self.shared.mkdir()
        self.own.mkdir()
        self.pdf_path = root / 'shared-book.pdf'
        doc = fitz.open()
        for n in range(3):
            page = doc.new_page()
            page.insert_text((72, 72), f'Page {n + 1} test text')
        doc.save(self.pdf_path)
        doc.close()
        self.shared_library = [{
            'id': 'shared001', 'title': 'Shared test book', 'author': 'Test Author',
            'path': str(self.pdf_path), 'format': '.pdf', 'page_count': 3, 'page': 1,
            'progress': 66
        }]
        self.library_file = self.shared / 'library.json'
        self.library_file.write_text(json.dumps(self.shared_library), encoding='utf-8')
        self.original_shared_bytes = self.library_file.read_bytes()
        self.backend = HeshmatBackend(self.shared, self.own)

    def tearDown(self):
        self.backend.shutdown()
        self.temp.cleanup()

    def test_reads_heshbil_library_without_changing_it(self):
        result = self.backend.get_library()
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['books'][0]['source'], 'Heshbil')
        self.assertEqual(self.library_file.read_bytes(), self.original_shared_bytes)

    def test_reading_progress_is_saved_only_in_heshmat(self):
        opened = self.backend.open_book('shared001')
        self.assertTrue(opened['ok'])
        self.assertEqual(opened['page'], 1)
        page = self.backend.set_page(2)
        self.assertTrue(page['ok'])
        self.assertEqual(page['page'], 2)
        self.assertEqual(self.library_file.read_bytes(), self.original_shared_bytes)
        state = json.loads((self.own / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual(state['progress']['shared001']['page'], 2)
        self.assertTrue(state['last_opened']['shared001'])

    def test_pdf_page_thumbnails_return_small_images_in_batches(self):
        self.backend.open_book('shared001')
        result = self.backend.get_page_thumbnails(1, 2)
        self.assertTrue(result['ok'])
        self.assertEqual(result['start'], 1)
        self.assertEqual(result['page_count'], 3)
        self.assertEqual([item['page'] for item in result['pages']], [1, 2])
        self.assertTrue(all(item['image'] for item in result['pages']))
        self.assertFalse(result['has_more'])

    def test_pdf_page_is_rendered(self):
        self.backend.open_book('shared001')
        result = self.backend.get_page(0)
        self.assertTrue(result['ok'])
        self.assertTrue(result['image'])
        self.assertIn('Page 1', result['text'])


    def test_native_pdf_extraction_keeps_two_column_reading_order(self):
        path = Path(self.temp.name) / 'two-columns.pdf'
        doc = fitz.open()
        page = doc.new_page(width=612, height=792)
        page.insert_textbox(fitz.Rect(50, 50, 270, 700),
                            'LEFT COLUMN FIRST.\nLeft column second paragraph.', fontsize=11)
        page.insert_textbox(fitz.Rect(340, 50, 560, 700),
                            'RIGHT COLUMN FIRST.\nRight column second paragraph.', fontsize=11)
        doc.save(path)
        doc.close()
        result = self.backend.import_files([str(path)])
        self.assertTrue(result['ok'])
        from backend import stable_book_id
        book_id = stable_book_id(path.resolve())
        opened = self.backend.open_book(book_id)
        self.assertTrue(opened['ok'])
        text = opened['render']['text']
        self.assertLess(text.index('LEFT COLUMN FIRST'), text.index('Left column second'))
        self.assertLess(text.index('Left column second'), text.index('RIGHT COLUMN FIRST'))
        self.assertLess(text.index('RIGHT COLUMN FIRST'), text.index('Right column second'))


    def test_native_pdf_extraction_keeps_two_page_spread_order(self):
        path = Path(self.temp.name) / 'wide-spread.pdf'
        doc = fitz.open()
        page = doc.new_page(width=1200, height=700)
        # Mimic the user's facing-page sample: the right page starts high,
        # while the left page has a large blank upper region and begins lower.
        page.insert_textbox(fitz.Rect(55, 245, 550, 650),
                            'CHAPTER 11\nHow to use constructive imagination\n'
                            'There are six sequential steps to follow.\n'
                            '1. Select areas.\n2. Evaluate the areas.\n3. Define each area.', fontsize=14)
        page.insert_textbox(fitz.Rect(650, 55, 1145, 650),
                            'First, identify some areas in which you can recognize\n'
                            'that you have some potential.\nRight page continues below.', fontsize=14)
        doc.save(path)
        doc.close()
        self.backend.import_files([str(path)])
        from backend import stable_book_id
        opened = self.backend.open_book(stable_book_id(path.resolve()))
        self.assertTrue(opened['ok'])
        text = opened['render']['text']
        self.assertLess(text.index('CHAPTER 11'), text.index('How to use constructive imagination'))
        self.assertLess(text.index('How to use constructive imagination'), text.index('There are six sequential steps'))
        self.assertLess(text.index('There are six sequential steps'), text.index('1. Select areas'))
        self.assertLess(text.index('3. Define each area'), text.index('First, identify some areas'))
        self.assertLess(text.index('First, identify some areas'), text.index('Right page continues below'))
        self.assertEqual(opened['render']['layout'], 'spread')


    def test_portrait_native_text_is_not_misclassified_as_spread(self):
        path = Path(self.temp.name) / 'portrait-text-layer.pdf'
        doc = fitz.open()
        page = doc.new_page(width=612, height=792)
        page.insert_textbox(fitz.Rect(55, 55, 550, 730),
                            'Then the bottom feU out.\n\n'
                            'I got a job at the finn which later became Paine Webber.\n\n'
                            'Bear Steams & Company. In 1980, we fonned JPK Industries.', fontsize=12)
        doc.save(path)
        doc.close()
        self.backend.import_files([str(path)])
        from backend import stable_book_id
        opened = self.backend.open_book(stable_book_id(path.resolve()))
        self.assertTrue(opened['ok'])
        self.assertEqual(opened['render']['layout'], 'blocks')
        self.assertIn('feU', opened['render']['text'])
        self.assertIn('Bear Steams', opened['render']['text'])


    def test_library_snapshot_is_reused_by_new_backend_instance(self):
        first = self.backend.get_library()
        self.assertEqual(first["count"], 1)
        self.assertTrue((self.own / "library_snapshot.json").exists())
        second = HeshmatBackend(self.shared, self.own)
        try:
            from unittest.mock import patch
            with patch.object(second, "_read_json_list", side_effect=AssertionError("source JSON reparsed")):
                result = second.get_library()
            self.assertEqual(result["count"], 1)
            self.assertEqual(result["books"][0]["title"], "Shared test book")
        finally:
            second.shutdown()

    def test_pywebview_api_has_no_public_window_or_backend_attributes(self):
        from backend import HeshmatApi
        api = HeshmatApi(self.backend)
        public_values = {k: v for k, v in vars(api).items() if not k.startswith("_")}
        self.assertEqual(public_values, {})
        self.assertTrue(hasattr(api, "get_library"))

    def test_new_import_is_stored_in_heshmat_only(self):
        new_path = Path(self.temp.name) / 'new-book.pdf'
        doc = fitz.open()
        doc.new_page().insert_text((72, 72), 'New local book')
        doc.save(new_path)
        doc.close()
        result = self.backend.import_files([str(new_path)])
        self.assertTrue(result['ok'])
        self.assertEqual(result['added'], 1)
        local = json.loads((self.own / 'library.json').read_text(encoding='utf-8'))
        self.assertEqual(local[0]['title'], 'new-book')
        self.assertEqual(self.library_file.read_bytes(), self.original_shared_bytes)

    def test_opening_first_page_is_remembered_as_continue_reading_book(self):
        (self.own / 'state.json').write_text(
            json.dumps({'progress': {'shared001': {'page': 0}}}), encoding='utf-8')
        opened = self.backend.open_book('shared001')
        self.assertTrue(opened['ok'])
        # The book is still on its first page, but opening it must be remembered.
        library = self.backend.get_library()
        self.assertEqual(library['last_book_id'], 'shared001')
        self.assertEqual(opened['page'], 0)
        state = json.loads((self.own / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual(state['last_book_id'], 'shared001')

    def test_last_opened_book_is_updated_when_switching_books(self):
        second_path = Path(self.temp.name) / 'second-book.txt'
        second_path.write_text('Second book text.', encoding='utf-8')
        self.backend.import_files([str(second_path)])
        from backend import stable_book_id
        second_id = stable_book_id(second_path.resolve())
        self.backend.open_book('shared001')
        self.backend.open_book(second_id)
        self.assertEqual(self.backend.get_library()['last_book_id'], second_id)

    def test_importing_a_file_already_in_heshbil_is_skipped(self):
        result = self.backend.import_files([str(self.pdf_path)])
        self.assertTrue(result['ok'])
        self.assertEqual(result['added'], 0)
        self.assertEqual(result['skipped'], 1)
        self.assertFalse((self.own / 'library.json').exists())
        self.assertEqual(self.library_file.read_bytes(), self.original_shared_bytes)
        library = self.backend.get_library()
        self.assertEqual(library['count'], 1)
        self.assertEqual(library['books'][0]['source'], 'Heshbil')

    def test_importing_same_file_twice_does_not_create_duplicates(self):
        new_path = Path(self.temp.name) / 'duplicate-book.txt'
        new_path.write_text('A small test book.', encoding='utf-8')
        first = self.backend.import_files([str(new_path)])
        second = self.backend.import_files([str(new_path), str(new_path)])
        self.assertEqual(first['added'], 1)
        self.assertEqual(second['added'], 0)
        self.assertEqual(second['skipped'], 2)
        local = json.loads((self.own / 'library.json').read_text(encoding='utf-8'))
        self.assertEqual(len(local), 1)

    def test_importing_a_batch_with_duplicate_paths_adds_only_once(self):
        new_path = Path(self.temp.name) / 'batch-book.txt'
        new_path.write_text('Batch import test.', encoding='utf-8')
        result = self.backend.import_files([str(new_path), str(new_path)])
        self.assertEqual(result['added'], 1)
        self.assertEqual(result['skipped'], 1)
        local = json.loads((self.own / 'library.json').read_text(encoding='utf-8'))
        self.assertEqual(len(local), 1)

    def test_import_errors_do_not_overwrite_existing_library(self):
        existing_path = Path(self.temp.name) / 'keep.txt'
        existing_path.write_text('Keep me.', encoding='utf-8')
        self.backend.import_files([str(existing_path)])
        before = (self.own / 'library.json').read_bytes()
        missing_path = Path(self.temp.name) / 'missing.pdf'
        result = self.backend.import_files([str(missing_path)])
        self.assertEqual(result['added'], 0)
        self.assertTrue(result['errors'])
        self.assertEqual((self.own / 'library.json').read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
