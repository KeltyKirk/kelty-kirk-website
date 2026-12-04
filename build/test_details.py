import os
import shutil
import tempfile
import unittest

from dates import drop_bad_map_link, found_sheets, has_more, map_link_ok


# why-test: logic – a sheet listed but missing from content/files must not count as
# something to show, or the More about this button opens on nothing; and the build
# has to know which file is missing to list it on the editors' checklist.
class MissingSheet(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        os.makedirs(os.path.join(self.root, "content", "files"))
        with open(os.path.join(self.root, "content", "files", "here.pdf"), "wb") as f:
            f.write(b"%PDF")

    def test_found_and_missing_split(self):
        found, missing = found_sheets([{"label": "Here", "file": "content/files/here.pdf"},
                                       {"label": "Gone", "file": "/content/files/gone.pdf"}], self.root)
        self.assertEqual([(rel, label) for rel, _, label in found], [("content/files/here.pdf", "Here")])
        self.assertEqual(missing, ["content/files/gone.pdf"])

    def test_missing_sheet_alone_gives_no_more(self):
        details = {"attachments": [{"label": "Gone", "file": "content/files/gone.pdf"}]}
        found, _ = found_sheets(details["attachments"], self.root)
        self.assertFalse(has_more(details, found))

    def test_present_sheet_or_text_gives_more(self):
        found, _ = found_sheets([{"file": "content/files/here.pdf"}], self.root)
        self.assertTrue(has_more({}, found))
        self.assertTrue(has_more({"description": "Four studies."}, []))


# why-test: logic – a map link that is not a full https address or the Access and
# parking page becomes a link to a page on this site that does not exist.
class MapLink(unittest.TestCase):
    def test_good_links(self):
        for link in ("", "https://www.openstreetmap.org/way/1", "access-and-parking.html"):
            self.assertTrue(map_link_ok(link), link)

    def test_bad_links(self):
        for link in ("www.openstreetmap.org", "http://example.org", "https://", "access-and-parking",
                     "javascript:alert(1)", "https://a b"):
            self.assertFalse(map_link_ok(link), link)

    def test_bad_link_dropped_and_reported(self):
        place = {"name": "Hall", "map_link": "www.maps.example"}
        kept, bad = drop_bad_map_link(place)
        self.assertNotIn("map_link", kept)
        self.assertEqual(bad, "www.maps.example")
        self.assertEqual(place["map_link"], "www.maps.example")

    def test_good_link_untouched(self):
        place = {"name": "Hall", "map_link": "access-and-parking.html"}
        self.assertEqual(drop_bad_map_link(place), (place, ""))


if __name__ == "__main__":
    unittest.main()
